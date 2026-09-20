"""Re-derive entities from stored API responses, without touching the network.

``raw_payloads`` exists so a mapper improvement can be applied to everything already
fetched. This is the tool that does it: it replays each stored payload through the current
schemas and mappers and re-upserts the result.
"""

from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

import structlog

from spotify_scraper.domain.models import (
    Album,
    Artist,
    ArtistCredit,
    Playlist,
    RawPayload,
    SourceId,
    Track,
)
from spotify_scraper.domain.ports import UnitOfWork, UnitOfWorkFactory
from spotify_scraper.infrastructure.spotify import mappers
from spotify_scraper.infrastructure.spotify.schemas import (
    AlbumSchema,
    ArtistSchema,
    PlaylistItemSchema,
    PlaylistSchema,
    SavedAlbumSchema,
    SavedTrackSchema,
    TrackSchema,
)

log = structlog.get_logger(__name__)


@dataclass(slots=True)
class Derived:
    """Entities recovered from one batch of payloads."""

    artists: list[Artist] = field(default_factory=list)
    albums: list[Album] = field(default_factory=list)
    album_stubs: list[Album] = field(default_factory=list)
    tracks: list[Track] = field(default_factory=list)
    playlists: list[Playlist] = field(default_factory=list)
    credits: list[ArtistCredit] = field(default_factory=list)

    def add_track(self, track: Track | None) -> None:
        if track is None:
            return
        self.tracks.append(track)
        self.credits.extend(track.artists)
        if track.album is not None:
            self.album_stubs.append(track.album)
            self.credits.extend(track.album.artists)

    def add_album(self, album: Album | None) -> None:
        if album is None:
            return
        self.albums.append(album)
        self.credits.extend(album.artists)
        # A full album payload carried its first page of tracks; a mapper that once
        # dropped them can hand them back from here without touching the network.
        for track in album.tracks:
            self.add_track(track)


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
    if endpoint.startswith("/playlists/") and endpoint.endswith("/items"):
        return _from_playlist_item
    return next(
        (handler for prefix, handler in PREFIX_HANDLERS if endpoint.startswith(prefix)),
        None,
    )


@dataclass(frozen=True, slots=True)
class BackfillReport:
    payloads_read: int
    payloads_skipped: int
    counters: dict[str, int]
    dry_run: bool

    def as_dict(self) -> dict[str, object]:
        return {
            "payloads_read": self.payloads_read,
            "payloads_skipped": self.payloads_skipped,
            "counters": self.counters,
            "dry_run": self.dry_run,
        }


class BackfillUseCase:
    """Replays stored payloads through the current mappers.

    It only fills in attributes, so it creates no task and writes no provenance links: the
    entities already carry the links of whatever task first fetched them.
    """

    def __init__(self, uow_factory: UnitOfWorkFactory, *, batch_size: int = 500) -> None:
        self._uow_factory = uow_factory
        self._batch_size = batch_size

    async def execute(
        self,
        *,
        endpoint: str | None = None,
        dry_run: bool = False,
    ) -> BackfillReport:
        counters: Counter[str] = Counter()
        read = skipped = 0

        async with self._uow_factory() as uow:
            async for payloads in uow.catalog.iter_raw_payloads(
                endpoint=endpoint, batch_size=self._batch_size
            ):
                derived, batch_skipped = _derive(payloads)
                read += len(payloads)
                skipped += batch_skipped
                if not dry_run:
                    await self._write(uow, derived)
                _count(derived, counters)
            if not dry_run:
                await uow.commit()

        return BackfillReport(
            payloads_read=read,
            payloads_skipped=skipped,
            counters=dict(counters),
            dry_run=dry_run,
        )

    async def _write(self, uow: UnitOfWork, derived: Derived) -> None:
        await uow.catalog.upsert_artist_credits(derived.credits)
        await uow.catalog.upsert_artists(derived.artists)
        await uow.catalog.upsert_albums(derived.albums)
        await uow.catalog.upsert_album_stubs(derived.album_stubs)
        await uow.catalog.upsert_playlists(derived.playlists)
        await uow.catalog.upsert_tracks(derived.tracks)


def _derive(payloads: Sequence[RawPayload]) -> tuple[Derived, int]:
    derived = Derived()
    skipped = 0
    for payload in payloads:
        handler = handler_for(payload.endpoint)
        if handler is None:
            skipped += 1
            log.warning("no backfill handler for endpoint", endpoint=payload.endpoint)
            continue
        handler(payload.payload, derived)
    return derived, skipped


def _count(derived: Derived, counters: Counter[str]) -> None:
    counters["artists"] += len(derived.artists)
    counters["albums"] += len(derived.albums)
    counters["album_details"] += len(derived.album_stubs)
    counters["tracks"] += len(derived.tracks)
    counters["playlists"] += len(derived.playlists)
