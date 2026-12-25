import asyncio
from collections.abc import AsyncIterator, Callable, Coroutine, Iterable, Sequence
from datetime import UTC, datetime
from typing import Any

import httpx
import structlog

from uyecat.domain.errors import (
    ArtistNotFoundError,
)
from uyecat.domain.models import (
    Album,
    AlbumGroup,
    Artist,
    ArtistAlbumLink,
    EntityType,
    Fetched,
    RawPayload,
    SearchPage,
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
    SpotifyEndpointRetiredError,
    SpotifyNotFoundError,
    SpotifyUndocumentedError,
)
from uyecat.infra.spotify.labels import (
    UNDOCUMENTED_LABEL_FILTER,
    label_query,
)
from uyecat.infra.spotify.pagination import (
    SAFE_PAGE_LIMIT,
    iter_items,
)
from uyecat.infra.spotify.parsing import (
    parse,
)
from uyecat.infra.spotify.schemas import (
    AlbumSchema,
    AlbumSearchSchema,
    ArtistSchema,
    ArtistSearchSchema,
    SeveralAlbumsSchema,
    SeveralTracksSchema,
    SimplifiedAlbumSchema,
    SimplifiedTrackSchema,
    TrackSchema,
)

log = structlog.get_logger(__name__)

ALBUM_BATCH_SIZE = 20
TRACK_BATCH_SIZE = 50

# /search refuses an offset past this, so one query reaches at most 1000 hits.
SEARCH_OFFSET_CAP = 1000


class SpotifyCatalogGateway:
    """Reads the Spotify catalog and maps it onto domain entities.

    Batch endpoints (``/albums?ids=``, ``/tracks?ids=``) are marked deprecated upstream. They are
    used only when explicitly allowed, and are disabled for the rest of the run on first refusal.
    """

    def __init__(
        self,
        client: SpotifyHttpClient,
        *,
        market: str | None = None,
        album_page_size: int = SAFE_PAGE_LIMIT,
        track_page_size: int = TRACK_BATCH_SIZE,
        allow_deprecated: bool = False,
        allow_undocumented: bool = False,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._client = client
        self._market = market
        self._album_page_size = album_page_size
        self._track_page_size = track_page_size
        self._batch_enabled = allow_deprecated
        self._allow_undocumented = allow_undocumented
        self._clock = clock

    async def search_artists(self, query: str, limit: int) -> list[Artist]:
        """Return up to *limit* artists, paging on while the search has more.

        A page may hold fewer than it was asked for, and neither ``total`` nor ``next`` says
        where a search ends (see ``iter_label_albums``), so only an empty page does.
        """
        found: dict[str, Artist] = {}
        page_size = limit
        offset = 0
        while len(found) < limit and offset < SEARCH_OFFSET_CAP:
            params: dict[str, str | int | None] = {
                "q": query,
                "type": "artist",
                "limit": page_size,
                "offset": offset,
                "market": self._market,
            }
            try:
                payload = await self._client.get("/search", params)
            except SpotifyApiError as exc:
                if exc.status_code != httpx.codes.BAD_REQUEST or page_size <= SAFE_PAGE_LIMIT:
                    raise
                page_size = SAFE_PAGE_LIMIT
                continue
            page = parse(ArtistSearchSchema, payload, "/search").artists
            hits = len((payload.get("artists") or {}).get("items") or [])
            if not hits:
                break
            offset += hits
            for item in page.items if page else ():
                artist = mappers.to_artist(item)
                if artist is not None:
                    found.setdefault(artist.source_id.value, artist)
        return list(found.values())[:limit]

    async def iter_label_albums(
        self,
        label: str,
        *,
        years: tuple[int, int] | None = None,
    ) -> AsyncIterator[SearchPage]:
        """Yield pages of album ids a label search returns.

        Hits are simplified albums, which carry no ``label``, so these are candidates: the
        caller confirms each one against the real field on the full album.

        Paging runs until an empty page. Neither ``total`` nor ``next`` can be trusted to
        say when that is — ``total`` is a lower bound that grows as you page, and ``next``
        comes back null on the first page of a result set that has many more.
        """
        self._require_undocumented()
        offset = 0
        while offset < SEARCH_OFFSET_CAP:
            source_ids, hits = await self._search_albums(label, years, offset=offset)
            if not hits:
                return
            offset += hits
            yield SearchPage(source_ids=source_ids, truncated=offset >= SEARCH_OFFSET_CAP)
        log.warning(
            "label search reached the offset cap; narrow it with a year range",
            label=label,
            years=years,
            reachable=SEARCH_OFFSET_CAP,
        )

    async def _search_albums(
        self,
        label: str,
        years: tuple[int, int] | None,
        *,
        offset: int,
    ) -> tuple[tuple[SourceId, ...], int]:
        """Return the usable ids and the number of hits sent, which is what paging goes by."""
        params: dict[str, str | int | None] = {
            "q": label_query(label, years),
            "type": "album",
            "limit": SAFE_PAGE_LIMIT,
            "offset": offset,
            "market": self._market,
        }
        payload = await self._client.get("/search", params)
        page = parse(AlbumSearchSchema, payload, "/search").albums
        ids = tuple(mappers.source_id_of(item) for item in (page.items if page else ()) if item.id)
        return ids, len((payload.get("albums") or {}).get("items") or [])

    def _require_undocumented(self) -> None:
        """Refuse behaviour the OpenAPI schema does not describe unless it was asked for."""
        if self._allow_undocumented:
            return
        raise SpotifyUndocumentedError(UNDOCUMENTED_LABEL_FILTER)

    async def get_artist(self, artist_id: str) -> Fetched[Artist]:
        endpoint = f"/artists/{artist_id}"
        try:
            payload = await self._client.get(endpoint, {"market": self._market})
        except SpotifyNotFoundError as exc:
            raise ArtistNotFoundError(f"no artist with id {artist_id}") from exc
        artist = mappers.to_artist(parse(ArtistSchema, payload, endpoint))
        if artist is None:
            raise ArtistNotFoundError(f"artist {artist_id} came back without an id")
        return self._wrap(artist, EntityType.artist, artist.source_id, endpoint, payload)

    async def iter_artist_albums(
        self,
        artist_id: str,
        include_groups: Sequence[AlbumGroup],
    ) -> AsyncIterator[ArtistAlbumLink]:
        """Yield the artist's releases, once each.

        Every group is asked for by itself: the listing need not say which one an album
        belongs to. They go in the order ``AlbumGroup`` declares, whatever order was asked for,
        so an album in several groups counts as the artist's own before an appearance.
        """
        endpoint = f"/artists/{artist_id}/albums"
        seen: set[str] = set()
        for group in AlbumGroup:
            if group not in include_groups:
                continue
            async for item in iter_items(
                self._client,
                endpoint,
                page_size=self._album_page_size,
                params={"include_groups": group.value, "market": self._market},
            ):
                album = mappers.to_album(parse(SimplifiedAlbumSchema, item, endpoint))
                if album is None or album.source_id.value in seen:
                    continue
                seen.add(album.source_id.value)
                yield ArtistAlbumLink(
                    artist_source_id=SourceId(value=artist_id),
                    album_source_id=album.source_id,
                    album_group=group,
                )

    async def get_albums(self, album_ids: Sequence[str]) -> list[Fetched[Album]]:
        if self._batch_enabled and len(album_ids) > 1:
            try:
                return await self._get_albums_batched(album_ids)
            except SpotifyEndpointRetiredError as exc:
                self._disable_batch("/albums", exc)
        fetched = await _gather(self._get_album(i) for i in album_ids)
        return [item for item in fetched if item is not None]

    async def iter_album_tracks(self, album_id: str) -> AsyncIterator[Fetched[Track]]:
        endpoint = f"/albums/{album_id}/tracks"
        album_source_id = SourceId(value=album_id)
        async for item in iter_items(
            self._client,
            endpoint,
            page_size=self._track_page_size,
            params={"market": self._market},
        ):
            schema = parse(SimplifiedTrackSchema, item, endpoint)
            track = mappers.to_track(schema, album_source_id)
            if track is not None:
                yield self._wrap(track, EntityType.track, track.source_id, endpoint, item)

    async def get_tracks(self, track_ids: Sequence[str]) -> list[Fetched[Track]]:
        if self._batch_enabled and len(track_ids) > 1:
            try:
                return await self._get_tracks_batched(track_ids)
            except SpotifyEndpointRetiredError as exc:
                self._disable_batch("/tracks", exc)
        fetched = await _gather(self._get_track(i) for i in track_ids)
        return [item for item in fetched if item is not None]

    async def _get_album(self, album_id: str) -> Fetched[Album] | None:
        endpoint = f"/albums/{album_id}"
        try:
            payload = await self._client.get(endpoint, {"market": self._market})
        except SpotifyNotFoundError:
            log.warning("album not found", album_id=album_id)
            return None
        album = mappers.to_album(parse(AlbumSchema, payload, endpoint))
        if album is None:
            log.warning("album payload carried no id", album_id=album_id)
            return None
        return self._wrap(album, EntityType.album, album.source_id, endpoint, payload)

    async def _get_track(self, track_id: str) -> Fetched[Track] | None:
        endpoint = f"/tracks/{track_id}"
        try:
            payload = await self._client.get(endpoint, {"market": self._market})
        except SpotifyNotFoundError:
            log.warning("track not found", track_id=track_id)
            return None
        return self._track_from_schema(parse(TrackSchema, payload, endpoint), payload)

    async def _get_albums_batched(self, album_ids: Sequence[str]) -> list[Fetched[Album]]:
        results: list[Fetched[Album]] = []
        for chunk in _chunked(album_ids, ALBUM_BATCH_SIZE):
            payload = await self._client.get(
                "/albums",
                {"ids": ",".join(chunk), "market": self._market},
            )
            for schema, raw in zip(
                parse(SeveralAlbumsSchema, payload, "/albums").albums,
                payload.get("albums") or [],
                strict=False,
            ):
                if schema is None:
                    continue
                album = mappers.to_album(schema)
                if album is None:
                    continue
                results.append(
                    self._wrap(
                        album,
                        EntityType.album,
                        album.source_id,
                        f"/albums/{album.source_id.value}",
                        raw,
                    )
                )
        return results

    async def _get_tracks_batched(self, track_ids: Sequence[str]) -> list[Fetched[Track]]:
        results: list[Fetched[Track]] = []
        for chunk in _chunked(track_ids, TRACK_BATCH_SIZE):
            payload = await self._client.get(
                "/tracks",
                {"ids": ",".join(chunk), "market": self._market},
            )
            for schema, raw in zip(
                parse(SeveralTracksSchema, payload, "/tracks").tracks,
                payload.get("tracks") or [],
                strict=False,
            ):
                track = self._track_from_schema(schema, raw)
                if track is not None:
                    results.append(track)
        return results

    def _track_from_schema(
        self,
        schema: TrackSchema | None,
        raw: dict[str, Any],
    ) -> Fetched[Track] | None:
        if schema is None or schema.album is None or not schema.album.id:
            return None
        track = mappers.to_track(schema, SourceId(value=schema.album.id))
        if track is None:
            return None
        endpoint = f"/tracks/{track.source_id.value}"
        return self._wrap(track, EntityType.track, track.source_id, endpoint, raw)

    def _disable_batch(self, endpoint: str, exc: SpotifyEndpointRetiredError) -> None:
        self._batch_enabled = False
        log.warning("batch endpoint unavailable, falling back", endpoint=endpoint, reason=str(exc))

    def _wrap[T](
        self,
        value: T,
        entity_type: EntityType,
        source_id: SourceId,
        endpoint: str,
        payload: dict[str, Any],
    ) -> Fetched[T]:
        raw = RawPayload(
            entity_type=entity_type,
            entity_source_id=source_id,
            endpoint=endpoint,
            payload=payload,
            fetched_at=self._clock(),
        )
        return Fetched(value=value, raw=raw)


async def _gather[T](reads: Iterable[Coroutine[Any, Any, T]]) -> list[T]:
    """Run *reads* together. The first failure cancels the rest and is raised as it is.

    ``asyncio.gather`` would leave the rest running, spending requests nobody waits for.
    """
    try:
        async with asyncio.TaskGroup() as group:
            tasks = [group.create_task(read) for read in reads]
    except BaseExceptionGroup as failed:
        first = failed.exceptions[0]
    else:
        return [task.result() for task in tasks]
    raise first


def _chunked(values: Sequence[str], size: int) -> list[list[str]]:
    return [list(values[i : i + size]) for i in range(0, len(values), size)]
