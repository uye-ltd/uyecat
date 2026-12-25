"""Reads the signed-in user's library. Everything here needs user authorization."""

from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from typing import Any

import httpx
import structlog

from uyecat.domain.errors import (
    PlaylistUnavailableError,
    ScraperError,
)
from uyecat.domain.models import (
    Album,
    Artist,
    EntityType,
    Fetched,
    Playlist,
    PlaylistTrack,
    RawPayload,
    SavedItem,
    SourceId,
    Track,
)
from uyecat.infra.spotify import (
    mappers,
)
from uyecat.infra.spotify.client import (
    SpotifyHttpClient,
)
from uyecat.infra.spotify.errors import (
    SpotifyApiError,
)
from uyecat.infra.spotify.pagination import (
    iter_cursor_items,
    iter_items,
    iter_slots,
)
from uyecat.infra.spotify.parsing import (
    parse,
)
from uyecat.infra.spotify.schemas import (
    ArtistSchema,
    CurrentUserSchema,
    PlaylistItemSchema,
    PlaylistSchema,
    SavedAlbumSchema,
    SavedTrackSchema,
)

log = structlog.get_logger(__name__)

PAGE_SIZE = 50
_UNAVAILABLE = frozenset({httpx.codes.FORBIDDEN, httpx.codes.NOT_FOUND})


class SpotifyLibraryGateway:
    """The ``/me/*`` endpoints, plus playlist contents.

    Every read here is scoped to the authorized user, so the client must be carrying a
    user token rather than an app-only one.
    """

    def __init__(
        self,
        client: SpotifyHttpClient,
        *,
        market: str | None = None,
        page_size: int = PAGE_SIZE,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._client = client
        self._market = market
        self._page_size = page_size
        self._clock = clock

    async def current_user_id(self) -> str:
        payload = await self._client.get("/me")
        return parse(CurrentUserSchema, payload, "/me").id

    async def iter_followed_artists(self) -> AsyncIterator[Fetched[Artist]]:
        """Followed artists arrive as full objects, cursor-paged rather than by offset."""
        endpoint = "/me/following"
        async for item in iter_cursor_items(
            self._client,
            endpoint,
            page_size=self._page_size,
            container="artists",
            params={"type": "artist"},
        ):
            artist = mappers.to_artist(parse(ArtistSchema, item, endpoint))
            if artist is None:
                continue
            yield Fetched(
                value=artist,
                raw=self._raw(EntityType.artist, artist.source_id, endpoint, item),
            )

    async def iter_saved_tracks(self) -> AsyncIterator[SavedItem[Track]]:
        endpoint = "/me/tracks"
        async for item in iter_items(
            self._client,
            endpoint,
            page_size=self._page_size,
            params={"market": self._market},
        ):
            saved = parse(SavedTrackSchema, item, endpoint)
            if saved.track is None or saved.track.album is None or not saved.track.album.id:
                continue
            track = mappers.to_track(saved.track, SourceId(value=saved.track.album.id))
            if track is None:
                continue
            yield SavedItem(
                value=track,
                raw=self._raw(EntityType.track, track.source_id, endpoint, item),
                added_at=saved.added_at,
            )

    async def iter_saved_albums(self) -> AsyncIterator[SavedItem[Album]]:
        endpoint = "/me/albums"
        async for item in iter_items(
            self._client,
            endpoint,
            page_size=self._page_size,
            params={"market": self._market},
        ):
            saved = parse(SavedAlbumSchema, item, endpoint)
            album = mappers.to_album(saved.album) if saved.album else None
            if album is None:
                continue
            yield SavedItem(
                value=album,
                raw=self._raw(EntityType.album, album.source_id, endpoint, item),
                added_at=saved.added_at,
            )

    async def iter_my_playlists(self) -> AsyncIterator[Fetched[Playlist]]:
        endpoint = "/me/playlists"
        async for item in iter_items(self._client, endpoint, page_size=self._page_size):
            playlist = mappers.to_playlist(parse(PlaylistSchema, item, endpoint))
            if playlist is None:
                continue
            yield Fetched(
                value=playlist,
                raw=self._raw(EntityType.playlist, playlist.source_id, endpoint, item),
            )

    async def get_playlist(self, playlist_id: str) -> Fetched[Playlist]:
        endpoint = f"/playlists/{playlist_id}"
        payload = await self._client.get(endpoint, {"market": self._market})
        playlist = mappers.to_playlist(parse(PlaylistSchema, payload, endpoint))
        if playlist is None:
            raise ScraperError(f"playlist {playlist_id} came back without an id")
        return Fetched(
            value=playlist,
            raw=self._raw(EntityType.playlist, playlist.source_id, endpoint, payload),
        )

    async def iter_playlist_items(self, playlist_id: str) -> AsyncIterator[PlaylistTrack]:
        """Yield the playlist's tracks in order, skipping episodes and local files."""
        endpoint = f"/playlists/{playlist_id}/items"
        async for position, item in self._playlist_slots(endpoint):
            if item is None:
                continue
            entry = parse(PlaylistItemSchema, item, endpoint)
            # A removed track keeps its slot in the listing but carries no album id.
            if entry.item is None or entry.item.album is None or not entry.item.album.id:
                continue
            track = mappers.to_track(entry.item, SourceId(value=entry.item.album.id))
            if track is None:
                continue
            yield PlaylistTrack(
                track=track,
                position=position,
                raw=self._raw(EntityType.track, track.source_id, endpoint, item),
                added_at=entry.added_at,
                added_by_id=entry.added_by.id if entry.added_by else None,
                is_local=entry.is_local,
            )

    async def _playlist_slots(
        self, endpoint: str
    ) -> AsyncIterator[tuple[int, dict[str, Any] | None]]:
        """Yield the entries with their positions, counted from one."""
        try:
            async for place, item in iter_slots(
                self._client,
                endpoint,
                page_size=self._page_size,
                params={"market": self._market},
            ):
                yield place + 1, item
        except SpotifyApiError as exc:
            if exc.status_code in _UNAVAILABLE:
                raise PlaylistUnavailableError(str(exc)) from exc
            raise

    def _raw(
        self,
        entity_type: EntityType,
        source_id: SourceId,
        endpoint: str,
        payload: dict[str, Any],
    ) -> RawPayload:
        return RawPayload(
            entity_type=entity_type,
            entity_source_id=source_id,
            endpoint=endpoint,
            payload=payload,
            fetched_at=self._clock(),
        )
