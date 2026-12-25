"""Orchestrates a full catalog scrape for a single artist."""

from collections import Counter
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from itertools import batched
from uuid import UUID, uuid4

import structlog

from uyecat.app.albums import (
    DEFAULT_ALBUM_BATCH,
    AlbumBatch,
    AlbumFetcher,
    FailureStreak,
    incomplete,
)
from uyecat.app.dto import (
    ScrapeReport,
    ScrapeRequest,
)
from uyecat.app.progress import (
    NullProgressReporter,
)
from uyecat.app.quota import (
    remember,
)
from uyecat.app.stop import (
    StopController,
    StopReason,
)
from uyecat.app.tasks import (
    commit_progress,
    finish,
    guard_task,
    reopen,
)
from uyecat.domain.errors import (
    ArtistNotFoundError,
    QuotaExhaustedError,
    ScraperError,
)
from uyecat.domain.models import (
    Artist,
    ArtistAlbumLink,
    ArtistReference,
    EntityLink,
    EntityType,
    Fetched,
    ScrapeTask,
    TaskEntityRole,
    TaskKind,
    TaskStatus,
)
from uyecat.domain.ports import (
    CatalogGateway,
    ProgressReporter,
    UnitOfWorkFactory,
)

log = structlog.get_logger(__name__)


class ScrapeArtistUseCase:
    def __init__(
        self,
        gateway: CatalogGateway,
        uow_factory: UnitOfWorkFactory,
        *,
        parse_reference: Callable[[str], ArtistReference],
        album_batch_size: int = DEFAULT_ALBUM_BATCH,
        stop: StopController | None = None,
        progress: ProgressReporter | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._parse_reference = parse_reference
        self._stop = stop or StopController()
        self._gateway = gateway
        self._uow_factory = uow_factory
        self._album_batch_size = album_batch_size
        self._progress = progress or NullProgressReporter()
        self._clock = clock
        self._unreadable = FailureStreak()

    async def execute(
        self,
        request: ScrapeRequest,
        *,
        parent_id: UUID | None = None,
        existing_task: ScrapeTask | None = None,
        fresh_since: datetime | None = None,
    ) -> ScrapeReport:
        """Walk one artist. Albums stored in full since *fresh_since* are not fetched again.

        Without it everything is fetched. A resumed task passes its own start. *parent_id* is
        the task running this one now; only then is a spent quota raised rather than reported.
        """
        fetched_artist = await self._fetch_artist(request)
        artist = fetched_artist.value
        task = existing_task or self._new_task(artist, request, parent_id)
        async with guard_task(self._uow_factory, task, self._clock, enabled=not request.dry_run):
            if existing_task is not None:
                reopen(task)
            counters: Counter[str] = Counter()

            if not request.dry_run:
                await self._persist_start(task, fetched_artist, request)
            try:
                links = await self._collect_links(artist, request)
            except QuotaExhaustedError as exc:
                if request.dry_run:
                    raise
                self._stop.request(StopReason.quota, resets_at=exc.resets_at)
                await remember(self._uow_factory, exc)
                report = self._report(task, artist, TaskStatus.partial, counters, error=exc)
                await self._persist_finish(task)
                if parent_id is not None:
                    raise
                return report
            counters["releases_found"] = len(links)
            self._progress.set_total(len(links))

            if request.dry_run:
                return self._report(task, artist, TaskStatus.succeeded, counters, dry_run=True)

            status, error = await self._scrape_releases(
                task, request, links, counters, fresh_since, nested=parent_id is not None
            )
            finished = status is TaskStatus.succeeded
            if finished and incomplete(counters):
                status = TaskStatus.partial
            # Releases that are gone do not matter: asking again changes nothing. A failed read may.
            walked = finished and not counters["albums_failed"]
            report = self._report(task, artist, status, counters, error=error, ended=finished)
            async with self._uow_factory(task.id) as uow:
                if walked:
                    await uow.catalog.mark_catalog_completed(
                        artist.source_id, request.profile, self._clock()
                    )
                await uow.tasks.save_task(task)
                await uow.commit()
            return report

    async def _fetch_artist(self, request: ScrapeRequest) -> Fetched[Artist]:
        """Read the artist. There is no task yet, so a refusal here is only remembered."""
        try:
            return await self._gateway.get_artist(await self._resolve_artist_id(request))
        except QuotaExhaustedError as exc:
            if not request.dry_run:
                await remember(self._uow_factory, exc)
            raise

    async def _resolve_artist_id(self, request: ScrapeRequest) -> str:
        reference = self._parse_reference(request.reference)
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
        fresh_since: datetime | None,
        *,
        nested: bool,
    ) -> tuple[TaskStatus, ScraperError | None]:
        """Fetch and store the releases.

        *nested* says that a `deepen` is running this walk, not that the task once came from one:
        a child resumed by itself has nobody above it to count its units or catch its errors.
        """
        try:
            if fresh_since is not None:
                links = await self._skip_completed(task, request, links, counters, fresh_since)
            progressed = False
            for chunk in batched(links, self._album_batch_size, strict=False):
                if self._stop.check_after(progressed=progressed):
                    return TaskStatus.partial, None
                await self._process_album_batch(task, request, chunk, counters)
                progressed = True
                self._progress.advance(len(chunk))
                if not nested:
                    self._stop.note_unit(len(chunk))
        except QuotaExhaustedError as exc:
            # Caught before the general handler and re-raised on purpose. Swallowing it
            # into a failed report would tell a caller the artist was the problem, and
            # `deepen` would grind through every remaining artist against a spent quota.
            log.warning("artist scrape stopped on quota", artist=task.target)
            self._stop.request(StopReason.quota, resets_at=exc.resets_at)
            await remember(self._uow_factory, exc)
            await self._persist_finish(_stopped(task, counters, self._clock()))
            if nested:
                raise
            return TaskStatus.partial, exc
        except ScraperError as exc:
            log.exception("scrape failed", error=str(exc))
            return TaskStatus.failed, exc
        return TaskStatus.succeeded, None

    async def _skip_completed(
        self,
        task: ScrapeTask,
        request: ScrapeRequest,
        links: Sequence[ArtistAlbumLink],
        counters: Counter[str],
        fresh_since: datetime,
    ) -> list[ArtistAlbumLink]:
        """Record the releases that are stored already and return the ones still to fetch."""
        async with self._uow_factory(task.id) as uow:
            completed = await uow.queries.completed_albums(
                [link.album_source_id for link in links], request.album_profile, fresh_since
            )
            done = {album.source_id.value for album in completed}
            await uow.catalog.upsert_artist_album_links(
                [link for link in links if link.album_source_id.value in done]
            )
            await uow.provenance.link_stored_albums(task.id, [a.source_id for a in completed])
            counters["albums_skipped"] = len(done)
            await commit_progress(uow, task, counters)
        self._progress.advance(len(done))
        return [link for link in links if link.album_source_id.value not in done]

    async def _process_album_batch(
        self,
        task: ScrapeTask,
        request: ScrapeRequest,
        links: Sequence[ArtistAlbumLink],
        counters: Counter[str],
    ) -> None:
        fetcher = AlbumFetcher(
            self._gateway,
            fetch_tracks=request.fetch_tracks,
            fetch_full_tracks=request.fetch_full_tracks,
            streak=self._unreadable,
        )
        batch = await fetcher.fetch([link.album_source_id.value for link in links])
        known = {album.source_id.value for album in batch.albums}
        await self._persist_batch(
            task,
            request,
            batch,
            links=[link for link in links if link.album_source_id.value in known],
            counters=counters,
        )

    async def _persist_start(
        self,
        task: ScrapeTask,
        fetched_artist: Fetched[Artist],
        request: ScrapeRequest,
    ) -> None:
        async with self._uow_factory(task.id) as uow:
            await uow.tasks.save_task(task)
            await uow.catalog.upsert_artists([fetched_artist.value])
            await uow.provenance.link_entities(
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
                await uow.payloads.upsert_raw_payloads([fetched_artist.raw])
            await uow.commit()

    async def _persist_batch(
        self,
        task: ScrapeTask,
        request: ScrapeRequest,
        batch: AlbumBatch,
        *,
        links: Sequence[ArtistAlbumLink],
        counters: Counter[str],
    ) -> None:
        async with self._uow_factory(task.id) as uow:
            await uow.catalog.upsert_artist_credits(batch.credits)
            await uow.catalog.upsert_albums(batch.albums)
            await uow.catalog.upsert_artist_album_links(links)
            await uow.catalog.upsert_tracks(batch.tracks)
            await uow.catalog.mark_albums_completed(
                [album.source_id for album in batch.albums], request.album_profile, self._clock()
            )
            if request.store_raw_payloads:
                await uow.payloads.upsert_raw_payloads(batch.raw)
            staged = counters + batch.counters
            # Counter addition drops zero diagnostics; keep those useful for reports.
            for key in batch.counters:
                staged.setdefault(key, 0)
            await commit_progress(uow, task, staged)
        counters.clear()
        counters.update(staged)

    async def _persist_finish(self, task: ScrapeTask) -> None:
        async with self._uow_factory(task.id) as uow:
            await uow.tasks.save_task(task)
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
        error: ScraperError | None = None,
        dry_run: bool = False,
        ended: bool = False,
    ) -> ScrapeReport:
        """Close the task. A walk that has *ended* was not cut short, whatever was asked since."""
        cut = status is TaskStatus.partial and not ended
        reason = str(error) if error else None
        finish(task, status, self._clock(), reason)
        task.attempt_counters = dict(counters)
        return ScrapeReport(
            task_id=task.id,
            artist=artist,
            status=status,
            started_at=task.started_at,
            finished_at=task.finished_at,
            counters=dict(task.counters),
            attempt_counters=dict(counters),
            stop_reason=self._stop.check() if cut else None,
            error=reason,
            transient=status is TaskStatus.failed and error is not None and error.transient,
            dry_run=dry_run,
        )


def _stopped(task: ScrapeTask, counters: Counter[str], now: datetime) -> ScrapeTask:
    """Close a task the quota cut short, so it is never left saying `running`."""
    task.status = TaskStatus.partial
    task.attempt_counters = dict(counters)
    task.finished_at = now
    return task
