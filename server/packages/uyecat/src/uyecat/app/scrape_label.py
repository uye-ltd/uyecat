"""Collects a label's catalogue from search, confirming each hit against the real field.

Spotify has no label entity: the only trace of one is ``album.label``, free text that
arrives solely on a full album. Search can be asked for a label, but it answers with
simplified albums that do not carry the field, and the filter is loose. So a hit is a
*candidate*: it is fetched in full and kept or rejected on what the album itself says.

Rejected candidates are still stored — they were paid for and they are valid albums — but
linked to the task as ``discovered`` rather than ``member``, so "the label's catalogue"
stays exactly the set that was confirmed.
"""

from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import structlog

from uyecat.app.albums import (
    DEFAULT_ALBUM_BATCH,
    AlbumBatch,
    AlbumFetcher,
    incomplete,
)
from uyecat.app.estimates import (
    DEFAULT_READ_RATES,
    ReadRates,
    estimate_label_requests,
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
    fresh_since,
    guard_task,
    reopen,
)
from uyecat.domain.errors import (
    QuotaExhaustedError,
    ScraperError,
)
from uyecat.domain.labels import (
    labels_match,
    normalize_label,
)
from uyecat.domain.models import (
    Album,
    AlbumProfile,
    CompletedAlbum,
    EntityLink,
    EntityType,
    ScrapeTask,
    SourceId,
    TaskEntityRole,
    TaskKind,
    TaskStatus,
)
from uyecat.domain.ports import (
    CatalogGateway,
    ProgressReporter,
    UnitOfWork,
    UnitOfWorkFactory,
)

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class LabelRequest:
    label: str
    # Compare the label byte for byte instead of folding spellings together.
    exact: bool = False
    years: tuple[int, int] | None = None
    market: str | None = None
    fetch_tracks: bool = True
    fetch_full_tracks: bool = True
    store_raw_payloads: bool = True
    dry_run: bool = False

    @property
    def album_profile(self) -> AlbumProfile:
        return AlbumProfile(self.market, self.fetch_tracks, self.fetch_full_tracks)


@dataclass(frozen=True, slots=True)
class LabelReport:
    task_id: UUID
    label: str
    status: TaskStatus
    started_at: datetime
    candidates: int
    finished_at: datetime | None = None
    counters: dict[str, int] = field(default_factory=dict)
    attempt_counters: dict[str, int] = field(default_factory=dict)
    # Search could not page through every hit, so the catalogue is knowingly incomplete.
    truncated: bool = False
    stop_reason: StopReason | None = None
    error: str | None = None
    # Of a failed run: trying again later may help, as `ScraperError.transient` says.
    transient: bool = False
    dry_run: bool = False
    # Only a dry run prices the job; a real one has spent it.
    estimated_requests: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "task_id": str(self.task_id),
            "label": self.label,
            "status": self.status.value,
            "started_at": self.started_at.isoformat(),
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "candidates": self.candidates,
            "counters": self.counters,
            "attempt_counters": self.attempt_counters,
            "truncated": self.truncated,
            "stop_reason": self.stop_reason.value if self.stop_reason else None,
            "error": self.error,
            "dry_run": self.dry_run,
            "estimated_requests": self.estimated_requests,
        }


@dataclass(slots=True)
class _Progress:
    """What the walk has learned so far, across every batch."""

    candidates: int = 0
    pages: int = 0
    truncated: bool = False


class ScrapeLabelUseCase:
    """Walks a label search, confirms each candidate, and stores both outcomes.

    Candidates are handled a batch at a time — read, confirmed, written — so a run cut
    short by a budget, a signal or an exhausted quota keeps every batch it finished.
    """

    def __init__(
        self,
        gateway: CatalogGateway,
        uow_factory: UnitOfWorkFactory,
        *,
        batch_size: int = DEFAULT_ALBUM_BATCH,
        stop: StopController | None = None,
        progress: ProgressReporter | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        rates: ReadRates = DEFAULT_READ_RATES,
    ) -> None:
        self._gateway = gateway
        self._uow_factory = uow_factory
        self._batch_size = batch_size
        self._stop = stop or StopController()
        self._progress = progress or NullProgressReporter()
        self._clock = clock
        self._rates = rates

    async def execute(
        self, request: LabelRequest, *, existing_task: ScrapeTask | None = None
    ) -> LabelReport:
        task = existing_task or self._new_task(request)
        async with guard_task(self._uow_factory, task, self._clock, enabled=not request.dry_run):
            if existing_task is not None:
                reopen(task)
            counters: Counter[str] = Counter()
            seen = _Progress()

            if request.dry_run:
                await self._count_only(request, seen)
                report = self._report(task, TaskStatus.succeeded, counters, seen)
                return replace(report, estimated_requests=_estimate(request, seen, self._rates))

            async with self._uow_factory(task.id) as uow:
                await uow.tasks.save_task(task)
                await uow.commit()

            try:
                finished = await self._walk(
                    task,
                    request,
                    counters,
                    seen,
                    fresh_since=fresh_since(existing_task) if existing_task else None,
                )
            except QuotaExhaustedError as exc:
                self._stop.request(StopReason.quota, resets_at=exc.resets_at)
                log.warning("label scrape stopped on quota", label=request.label)
                await remember(self._uow_factory, exc)
                return await self._finish(task, TaskStatus.partial, counters, seen, error=str(exc))
            except ScraperError as exc:
                log.exception("label scrape failed", label=request.label)
                report = await self._finish(task, TaskStatus.failed, counters, seen, error=str(exc))
                return replace(report, transient=exc.transient)

            complete = finished and not incomplete(counters)
            status = TaskStatus.succeeded if complete else TaskStatus.partial
            return await self._finish(task, status, counters, seen, ended=finished)

    # --- walking ------------------------------------------------------------

    async def _count_only(self, request: LabelRequest, seen: _Progress) -> None:
        """Size the job from the search totals alone, without fetching any album."""
        async for page in self._gateway.iter_label_albums(request.label, years=request.years):
            seen.candidates += len(page.source_ids)
            seen.pages += 1
            seen.truncated |= page.truncated

    async def _walk(
        self,
        task: ScrapeTask,
        request: LabelRequest,
        counters: Counter[str],
        seen: _Progress,
        *,
        fresh_since: datetime | None,
    ) -> bool:
        """Handle every candidate. False when the run was asked to stop first."""
        progressed = False
        fetcher = AlbumFetcher(
            self._gateway,
            fetch_tracks=request.fetch_tracks,
            fetch_full_tracks=request.fetch_full_tracks,
        )
        pending: list[SourceId] = []
        async for page in self._gateway.iter_label_albums(request.label, years=request.years):
            seen.candidates += len(page.source_ids)
            if page.truncated:
                seen.truncated = True
                counters["truncated"] = 1
            self._progress.set_total(seen.candidates)
            due = list(page.source_ids)
            if fresh_since is not None and due:
                due = await self._skip_completed(task, request, due, counters, fresh_since)
            pending.extend(due)
            while len(pending) >= self._batch_size:
                if self._stop.check_after(progressed=progressed):
                    return False
                await self._handle(task, request, fetcher, pending[: self._batch_size], counters)
                progressed = True
                pending = pending[self._batch_size :]
        if pending:
            if self._stop.check_after(progressed=progressed):
                return False
            await self._handle(task, request, fetcher, pending, counters)
        return True

    async def _skip_completed(
        self,
        task: ScrapeTask,
        request: LabelRequest,
        candidates: list[SourceId],
        counters: Counter[str],
        fresh_since: datetime,
    ) -> list[SourceId]:
        """Record the candidates that are stored already and return the ones still to fetch."""
        async with self._uow_factory(task.id) as uow:
            completed = await uow.queries.completed_albums(
                candidates, request.album_profile, fresh_since
            )
            await uow.provenance.link_stored_albums(task.id, [a.source_id for a in completed])
            await self._promote(task, uow, _confirmed(completed, request))
            counters["albums_skipped"] += len(completed)
            await commit_progress(uow, task, counters)
        self._progress.advance(len(completed))
        done = {album.source_id.value for album in completed}
        return [candidate for candidate in candidates if candidate.value not in done]

    async def _handle(
        self,
        task: ScrapeTask,
        request: LabelRequest,
        fetcher: AlbumFetcher,
        candidates: list[SourceId],
        counters: Counter[str],
    ) -> None:
        batch = await fetcher.fetch([c.value for c in candidates])
        staged = Counter(counters)
        staged.update(batch.counters)
        confirmed = _confirmed(batch.albums, request)
        staged["confirmed"] += len(confirmed)
        staged["rejected"] += len(batch.albums) - len(confirmed)
        await self._persist(task, request, batch, confirmed, staged)
        counters.clear()
        counters.update(staged)
        self._progress.advance(len(candidates))
        self._stop.note_unit(len(candidates))

    async def _persist(
        self,
        task: ScrapeTask,
        request: LabelRequest,
        batch: AlbumBatch,
        confirmed: list[SourceId],
        counters: Counter[str],
    ) -> None:
        async with self._uow_factory(task.id) as uow:
            await uow.catalog.upsert_artist_credits(batch.credits)
            await uow.catalog.upsert_albums(batch.albums)
            await uow.catalog.upsert_tracks(batch.tracks)
            await uow.catalog.mark_albums_completed(
                [album.source_id for album in batch.albums], request.album_profile, self._clock()
            )
            await self._promote(task, uow, confirmed)
            if request.store_raw_payloads:
                await uow.payloads.upsert_raw_payloads(batch.raw)
            await commit_progress(uow, task, counters)

    async def _promote(self, task: ScrapeTask, uow: UnitOfWork, confirmed: list[SourceId]) -> None:
        """Raise the confirmed albums above the candidates that merely came back."""
        if not confirmed:
            return
        await uow.provenance.link_entities(
            task.id,
            EntityType.album,
            [
                EntityLink(source_id=source_id, role=TaskEntityRole.member)
                for source_id in confirmed
            ],
        )

    # --- task bookkeeping ---------------------------------------------------

    def _new_task(self, request: LabelRequest) -> ScrapeTask:
        return ScrapeTask(
            id=uuid4(),
            kind=TaskKind.label,
            status=TaskStatus.running,
            started_at=self._clock(),
            # The folded name, so two spellings of one label share a target.
            target=request.label if request.exact else normalize_label(request.label),
            params={
                "label": request.label,
                "exact": request.exact,
                "years": list(request.years) if request.years else None,
                "market": request.market,
                "fetch_tracks": request.fetch_tracks,
                "fetch_full_tracks": request.fetch_full_tracks,
                "store_raw_payloads": request.store_raw_payloads,
                "dry_run": request.dry_run,
            },
        )

    async def _finish(
        self,
        task: ScrapeTask,
        status: TaskStatus,
        counters: Counter[str],
        seen: _Progress,
        *,
        error: str | None = None,
        ended: bool = False,
    ) -> LabelReport:
        finish(task, status, self._clock(), error)
        task.attempt_counters = dict(counters)
        async with self._uow_factory(task.id) as uow:
            await uow.tasks.save_task(task)
            await uow.commit()
        return self._report(task, status, counters, seen, error=error, ended=ended)

    def _report(
        self,
        task: ScrapeTask,
        status: TaskStatus,
        counters: Counter[str],
        seen: _Progress,
        *,
        error: str | None = None,
        ended: bool = False,
    ) -> LabelReport:
        """Describe the run. One that has *ended* was not cut short, whatever was asked since."""
        cut = status is TaskStatus.partial and not ended
        return LabelReport(
            task_id=task.id,
            label=str(task.params["label"]),
            status=status,
            started_at=task.started_at,
            finished_at=task.finished_at,
            candidates=seen.candidates,
            counters=dict(task.counters),
            attempt_counters=dict(counters),
            truncated=seen.truncated,
            stop_reason=self._stop.check() if cut else None,
            error=error,
            dry_run=bool(task.params.get("dry_run")),
        )


def _estimate(request: LabelRequest, seen: _Progress, rates: ReadRates) -> int:
    return estimate_label_requests(
        seen.candidates,
        rates,
        # A walk ends on an empty page, except where the search cap ends it first.
        search_requests=seen.pages + (0 if seen.truncated else 1),
        # Without track lists there are no tracks to read in full.
        full_tracks=request.fetch_tracks and request.fetch_full_tracks,
    )


def _confirmed(albums: Sequence[Album | CompletedAlbum], request: LabelRequest) -> list[SourceId]:
    return [
        album.source_id
        for album in albums
        if labels_match(album.label, request.label, exact=request.exact)
    ]
