"""Doubles the library and the manager tests share."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass, field, replace

from uyecat.domain.models import (
    Album,
    AlbumGroup,
    Artist,
    ArtistAlbumLink,
    EntityType,
    Fetched,
    SearchPage,
    SourceId,
    Track,
)
from uyecat.infra.spotify.user_auth import UserToken
from uyecat_tests.factories import make_raw_payload

_PLACEHOLDER_ARTIST = Artist(source_id=SourceId(value="placeholder"), name="Placeholder")


def wrap[T](value: T, entity_type: EntityType, source_id: SourceId) -> Fetched[T]:
    return Fetched(
        value=value,
        raw=make_raw_payload(
            entity_type=entity_type,
            entity_source_id=source_id,
            endpoint=f"/{entity_type.value}s/{source_id.value}",
        ),
    )


@dataclass
class FakeGateway:
    """Serves prepared catalog data and records what was asked for."""

    artist: Artist = field(default_factory=lambda: _PLACEHOLDER_ARTIST)
    links: list[ArtistAlbumLink] = field(default_factory=list)
    albums: dict[str, Album] = field(default_factory=dict)
    album_tracks: dict[str, list[Track]] = field(default_factory=dict)
    full_tracks: dict[str, Track] = field(default_factory=dict)
    search_results: list[Artist] = field(default_factory=list)
    searched: list[str] = field(default_factory=list)
    album_batches: list[list[str]] = field(default_factory=list)
    track_batches: list[list[str]] = field(default_factory=list)
    album_track_calls: list[str] = field(default_factory=list)
    artist_calls: int = 0
    # Pages of candidate ids a label search hands back, keyed by label.
    label_hits: dict[str, list[SearchPage]] = field(default_factory=dict)
    label_searches: list[tuple[str, tuple[int, int] | None]] = field(default_factory=list)
    fail_on_album: str | None = None
    # Raised instead of serving the entity, to stand in for an upstream refusal.
    artist_failure: Exception | None = None
    artist_failures: dict[str, Exception] = field(default_factory=dict)
    album_failure: Exception | None = None
    # By album id: reading the album, alone or in a batch, and listing its tracks.
    album_failures: dict[str, Exception] = field(default_factory=dict)
    album_track_failures: dict[str, Exception] = field(default_factory=dict)
    label_search_failure: Exception | None = None

    async def search_artists(self, query: str, limit: int) -> list[Artist]:
        self.searched.append(query)
        return self.search_results[:limit]

    async def get_artist(self, artist_id: str) -> Fetched[Artist]:
        self.artist_calls += 1
        if self.artist_failure is not None:
            raise self.artist_failure
        if artist_id in self.artist_failures:
            raise self.artist_failures[artist_id]
        asked_for = SourceId(value=artist_id)
        return wrap(replace(self.artist, source_id=asked_for), EntityType.artist, asked_for)

    async def iter_artist_albums(
        self, artist_id: str, include_groups: Sequence[AlbumGroup]
    ) -> AsyncIterator[ArtistAlbumLink]:
        for link in self.links:
            if link.artist_source_id.value == artist_id and link.album_group in include_groups:
                yield link

    async def get_albums(self, album_ids: Sequence[str]) -> list[Fetched[Album]]:
        self.album_batches.append(list(album_ids))
        if self.album_failure is not None:
            raise self.album_failure
        for album_id in album_ids:
            if album_id in self.album_failures:
                raise self.album_failures[album_id]
        if self.fail_on_album in album_ids:
            raise RuntimeError("upstream exploded")
        return [
            wrap(self.albums[i], EntityType.album, SourceId(value=i))
            for i in album_ids
            if i in self.albums
        ]

    async def iter_label_albums(
        self,
        label: str,
        *,
        years: tuple[int, int] | None = None,
    ) -> AsyncIterator[SearchPage]:
        self.label_searches.append((label, years))
        if self.label_search_failure is not None:
            raise self.label_search_failure
        for page in self.label_hits.get(label, []):
            yield page

    async def iter_album_tracks(self, album_id: str) -> AsyncIterator[Fetched[Track]]:
        self.album_track_calls.append(album_id)
        if album_id in self.album_track_failures:
            raise self.album_track_failures[album_id]
        for track in self.album_tracks.get(album_id, []):
            yield wrap(track, EntityType.track, track.source_id)

    async def get_tracks(self, track_ids: Sequence[str]) -> list[Fetched[Track]]:
        self.track_batches.append(list(track_ids))
        return [
            wrap(self.full_tracks[i], EntityType.track, SourceId(value=i))
            for i in track_ids
            if i in self.full_tracks
        ]


@dataclass
class FakeTokenStore:
    tokens: dict[str, UserToken] = field(default_factory=dict)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def load(self, client_id: str) -> UserToken | None:
        return self.tokens.get(client_id)

    async def save(self, token: UserToken) -> None:
        self.tokens[token.client_id] = token

    async def renew(
        self, client_id: str, change: Callable[[UserToken | None], Awaitable[UserToken]]
    ) -> UserToken:
        async with self._lock:
            token = await change(self.tokens.get(client_id))
            self.tokens[client_id] = token
            return token

    async def delete(self, client_id: str) -> None:
        self.tokens.pop(client_id, None)
