"""Re-derive entities from stored API responses, without touching the network.

``raw_payloads`` exists so a mapper improvement can be applied to everything already
fetched. This is the tool that does it: it replays each stored payload through the current
schemas and mappers and re-upserts the result.
"""

import re
from collections.abc import Callable
from functools import partial
from typing import Any, Final

import structlog

from spotify_scraper.domain.errors import ScraperError
from spotify_scraper.domain.harvest import Derived
from spotify_scraper.domain.models import (
    DataSource,
    RawPayload,
    SourceId,
)
from spotify_scraper.infra.spotify import mappers
from spotify_scraper.infra.spotify.schemas import (
    AlbumSchema,
    ArtistSchema,
    PlaylistItemSchema,
    PlaylistSchema,
    SavedAlbumSchema,
    SavedTrackSchema,
    SimplifiedTrackSchema,
    TrackSchema,
)

log = structlog.get_logger(__name__)


def _from_saved_track(payload: dict[str, Any], into: Derived) -> None:
    saved = SavedTrackSchema.model_validate(payload)
    if saved.track is None or saved.track.album is None or not saved.track.album.id:
        return
    into.add_track(mappers.to_track(saved.track, SourceId(value=saved.track.album.id)))


def _from_saved_album(payload: dict[str, Any], into: Derived) -> None:
    saved = SavedAlbumSchema.model_validate(payload)
    if saved.album is not None:
        into.add_album(mappers.to_album(saved.album))


def _from_playlist_item(payload: dict[str, Any], into: Derived) -> None:
    entry = PlaylistItemSchema.model_validate(payload)
    if entry.track is None or entry.track.album is None or not entry.track.album.id:
        return
    into.add_track(mappers.to_track(entry.track, SourceId(value=entry.track.album.id)))


def _from_artist(payload: dict[str, Any], into: Derived) -> None:
    artist = mappers.to_artist(ArtistSchema.model_validate(payload))
    if artist is not None:
        into.artists.append(artist)


def _from_album(payload: dict[str, Any], into: Derived) -> None:
    into.add_album(mappers.to_album(AlbumSchema.model_validate(payload)))


def _from_track(payload: dict[str, Any], into: Derived) -> None:
    schema = TrackSchema.model_validate(payload)
    if schema.album is None or not schema.album.id:
        return
    into.add_track(mappers.to_track(schema, SourceId(value=schema.album.id)))


def _from_playlist(payload: dict[str, Any], into: Derived) -> None:
    playlist = mappers.to_playlist(PlaylistSchema.model_validate(payload))
    if playlist is not None:
        into.playlists.append(playlist)


type Handler = Callable[[dict[str, Any], Derived], None]

# Exact endpoints first; the playlist-items endpoint carries an id, so it matches by shape.
HANDLERS: Final[dict[str, Handler]] = {
    "/me/tracks": _from_saved_track,
    "/me/albums": _from_saved_album,
    "/me/following": _from_artist,
    "/me/playlists": _from_playlist,
}


# Endpoints that carry an id, matched by shape. Order matters only for /playlists/.
PREFIX_HANDLERS: Final[tuple[tuple[str, Handler], ...]] = (
    ("/artists/", _from_artist),
    ("/albums/", _from_album),
    ("/tracks/", _from_track),
    ("/playlists/", _from_playlist),
)


def handler_for(endpoint: str) -> Handler | None:
    """Pick the parser for a stored endpoint, by exact match then by shape."""
    if endpoint in HANDLERS:
        return HANDLERS[endpoint]
    match = re.fullmatch(r"/albums/([^/]+)/tracks", endpoint)
    if match:
        return partial(_from_album_track, album_id=match[1])
    if re.fullmatch(r"/playlists/[^/]+/items", endpoint):
        return _from_playlist_item
    return next(
        (
            handler
            for prefix, handler in PREFIX_HANDLERS
            if re.fullmatch(re.escape(prefix) + r"[^/]+", endpoint)
        ),
        None,
    )


def _from_album_track(payload: dict[str, Any], into: Derived, *, album_id: str) -> None:
    into.add_track(
        mappers.to_track(SimplifiedTrackSchema.model_validate(payload), SourceId(value=album_id))
    )


class SpotifyPayloadDecoder:
    def decode(self, payload: RawPayload) -> Derived | None:
        if payload.entity_source_id.source is not DataSource.spotify:
            return None
        handler = handler_for(payload.endpoint)
        if handler is None:
            return None
        derived = Derived()
        try:
            handler(payload.payload, derived)
        except ValueError as exc:
            raise ScraperError(f"invalid payload at {payload.endpoint}: {exc}") from exc
        return derived
