"""Orchestrates a full catalog scrape for a single artist."""

from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from itertools import batched
from uuid import UUID, uuid4

import structlog

from spotify_scraper.application.dto import ScrapeReport, ScrapeRequest
from spotify_scraper.application.progress import NullProgressReporter
from spotify_scraper.domain.errors import ArtistNotFoundError, ScraperError
from spotify_scraper.domain.models import (
    Album,
    Artist,
    ArtistAlbumLink,
    ArtistCredit,
    EntityLink,
    EntityType,
    Fetched,
    RawPayload,
    ScrapeTask,
    TaskEntityRole,
    TaskKind,
    TaskStatus,
    Track,
)
from spotify_scraper.domain.ports import CatalogGateway, ProgressReporter, UnitOfWorkFactory
from spotify_scraper.infrastructure.spotify.refs import parse_artist_ref

log = structlog.get_logger(__name__)

DEFAULT_ALBUM_BATCH = 20


class ScrapeArtistUseCase:
    def __init__(
        self,
        gateway: CatalogGateway,
        uow_factory: UnitOfWorkFactory,
        *,
        album_batch_size: int = DEFAULT_ALBUM_BATCH,
        progress: ProgressReporter | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._gateway = gateway
        self._uow_factory = uow_factory
        self._album_batch_size = album_batch_size
        self._progress = progress or NullProgressReporter()
        self._clock = clock

    async def execute(
        self,
        request: ScrapeRequest,
        *,
        parent_id: UUID | None = None,
    ) -> ScrapeReport:
        artist_id = await self._resolve_artist_id(request)
        fetched_artist = await self._gateway.get_artist(artist_id)
        artist = fetched_artist.value
        task = self._new_task(artist, request, parent_id)
        counters: Counter[str] = Counter()

        links = await self._collect_links(artist, request)
        counters["releases_found"] = len(links)
        self._progress.set_total(len(links))

        if request.dry_run:
            return self._report(task, artist, TaskStatus.succeeded, counters, dry_run=True)

        await self._persist_start(task, fetched_artist, request)
        status, error = await self._scrape_releases(task, request, links, counters)
        report = self._report(task, artist, status, counters, error=error)
        await self._persist_finish(task)
        return report

    async def _resolve_artist_id(self, request: ScrapeRequest) -> str:
        reference = parse_artist_ref(request.reference)
        if reference.artist_id:
            return reference.artist_id
        query = reference.query or ""
        matches = await self._gateway.search_artists(query, limit=1)
        if not matches:
            raise ArtistNotFoundError(f"no artist matches {query!r}")
        resolved = matches[0].source_id.value
        log.info("resolved artist by name", query=query, artist_id=resolved)
        return resolved

    async def _collect_links(self, artist: Artist, request: ScrapeRequest) -> list[ArtistAlbumLink]:
        return [
            link
            async for link in self._gateway.iter_artist_albums(
                artist.source_id.value, request.include_groups
            )
        ]

    async def _scrape_releases(
        self,
        task: ScrapeTask,
        request: ScrapeRequest,
        links: Sequence[ArtistAlbumLink],
        counters: Counter[str],
    ) -> tuple[TaskStatus, str | None]:
        try:
            for chunk in batched(links, self._album_batch_size, strict=False):
                await self._process_album_batch(task, request, chunk, counters)
                self._progress.advance(len(chunk))
        except ScraperError as exc:
            log.exception("scrape failed", error=str(exc))
            return TaskStatus.failed, str(exc)
        if counters["albums_missing"] or counters["tracks_missing"]:
            return TaskStatus.partial, None
        return TaskStatus.succeeded, None

    async def _process_album_batch(
        self,
        task: ScrapeTask,
        request: ScrapeRequest,
        links: Sequence[ArtistAlbumLink],
        counters: Counter[str],
    ) -> None:
        fetched_albums = await self._gateway.get_albums(
            [link.album_source_id.value for link in links]
        )
        albums = [item.value for item in fetched_albums]
        raw: list[RawPayload] = [item.raw for item in fetched_albums]
        counters["albums"] += len(albums)
        counters["albums_missing"] += len(links) - len(albums)

        tracks: list[Track] = []
        for album in albums:
            album_tracks, album_raw = await self._album_tracks(album, request, counters)
            tracks.extend(album_tracks)
            raw.extend(album_raw)
        counters["tracks"] += len(tracks)

        known = {album.source_id.value for album in albums}
        await self._persist_batch(
            task,
            request,
            albums=albums,
            links=[link for link in links if link.album_source_id.value in known],
            tracks=tracks,
            raw=raw,
        )

    async def _album_tracks(
        self,
        album: Album,
        request: ScrapeRequest,
        counters: Counter[str],
    ) -> tuple[list[Track], list[RawPayload]]:
        if not request.fetch_tracks:
            return [], []
        simplified = [item async for item in self._gateway.iter_album_tracks(album.source_id.value)]
        if not request.fetch_full_tracks or not simplified:
            return [item.value for item in simplified], [item.raw for item in simplified]

        full = await self._gateway.get_tracks([item.value.source_id.value for item in simplified])
        counters["tracks_missing"] += len(simplified) - len(full)
        by_id: dict[str, Fetched[Track]] = {item.value.source_id.value: item for item in full}
        chosen = [by_id.get(item.value.source_id.value, item) for item in simplified]
        # Keep the album we walked: a compilation track resolves to the same release.
        return (
            [replace(item.value, album_source_id=album.source_id) for item in chosen],
            [item.raw for item in chosen],
        )

    async def _persist_start(
        self,
        task: ScrapeTask,
        fetched_artist: Fetched[Artist],
        request: ScrapeRequest,
    ) -> None:
        async with self._uow_factory(task.id) as uow:
            await uow.catalog.save_task(task)
            await uow.catalog.upsert_artists([fetched_artist.value])
            await uow.catalog.link_entities(
                task.id,
                EntityType.artist,
                [
                    EntityLink(
                        source_id=fetched_artist.value.source_id,
                        role=TaskEntityRole.target,
                    )
                ],
            )
            if request.store_raw_payloads:
                await uow.catalog.upsert_raw_payloads([fetched_artist.raw])
            await uow.commit()

    async def _persist_batch(
        self,
        task: ScrapeTask,
        request: ScrapeRequest,
        *,
        albums: Sequence[Album],
        links: Sequence[ArtistAlbumLink],
        tracks: Sequence[Track],
        raw: Sequence[RawPayload],
    ) -> None:
        async with self._uow_factory(task.id) as uow:
            await uow.catalog.upsert_artist_credits(_credited_artists(albums, tracks))
            await uow.catalog.upsert_albums(albums)
            await uow.catalog.upsert_artist_album_links(links)
            await uow.catalog.upsert_tracks(tracks)
            if request.store_raw_payloads:
                await uow.catalog.upsert_raw_payloads(raw)
            await uow.commit()

    async def _persist_finish(self, task: ScrapeTask) -> None:
        async with self._uow_factory(task.id) as uow:
            await uow.catalog.save_task(task)
            await uow.commit()

    def _new_task(
        self,
        artist: Artist,
        request: ScrapeRequest,
        parent_id: UUID | None = None,
    ) -> ScrapeTask:
        return ScrapeTask(
            id=uuid4(),
            kind=TaskKind.artist_catalog,
            status=TaskStatus.running,
            started_at=self._clock(),
            target=artist.source_id.value,
            parent_id=parent_id,
            params={
                "reference": request.reference,
                "market": request.market,
                "include_groups": [group.value for group in request.include_groups],
                "fetch_tracks": request.fetch_tracks,
                "fetch_full_tracks": request.fetch_full_tracks,
                "store_raw_payloads": request.store_raw_payloads,
            },
        )

    def _report(
        self,
        task: ScrapeTask,
        artist: Artist,
        status: TaskStatus,
        counters: Counter[str],
        *,
        error: str | None = None,
        dry_run: bool = False,
    ) -> ScrapeReport:
        task.status = status
        task.error = error
        task.counters = dict(counters)
        task.finished_at = self._clock()
        return ScrapeReport(
            task_id=task.id,
            artist=artist,
            status=status,
            started_at=task.started_at,
            finished_at=task.finished_at,
            counters=dict(counters),
            error=error,
            dry_run=dry_run,
        )


def _credited_artists(albums: Sequence[Album], tracks: Sequence[Track]) -> list[ArtistCredit]:
    """Collaborators seen on releases and tracks, stored as placeholders."""
    seen: dict[str, ArtistCredit] = {}
    for album in albums:
        seen.update({credit.source_id.value: credit for credit in album.artists})
    for track in tracks:
        seen.update({credit.source_id.value: credit for credit in track.artists})
    return list(seen.values())
