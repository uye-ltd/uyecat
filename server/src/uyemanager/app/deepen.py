"""Walks the full catalogue of artists the library sweeps only glimpsed.

Deepening is separated from sweeping because the two have nothing in common but their
input. A sweep is minutes; deepening every artist behind it is tens of thousands of
requests and days of quota. Tying them to one flag meant every attempt at the slow half
paid for the fast half again.

Which artists are owed is answered by a query over provenance rather than by a list
carried out of the sweep, so this can run days later, from any source, in slices. The query
passes over the child tasks of earlier deepenings, so the depth stays the same however often it
runs: the artists found while deepening somebody are stored, not deepened in their turn.
"""

from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any, NamedTuple
from uuid import UUID, uuid4

import structlog

from uyecat.app.dto import (
    ScrapeReport,
    ScrapeRequest,
)
from uyecat.app.estimates import (
    DEFAULT_READ_RATES,
    ReadRates,
)
from uyecat.app.progress import (
    NullProgressReporter,
)
from uyecat.app.scrape_artist import (
    ScrapeArtistUseCase,
)
from uyecat.app.stop import (
    MAX_CONSECUTIVE_FAILURES,
    StopController,
    StopReason,
)
from uyecat.app.tasks import (
    FRESH_SINCE,
    commit_progress,
    finish,
    guard_task,
    reopen,
)
from uyecat.domain.errors import (
    ArtistNotFoundError,
    NotAuthorizedError,
    QuotaExhaustedError,
    ScraperError,
)
from uyecat.domain.models import (
    AlbumGroup,
    CatalogProfile,
    DeepScope,
    PlaylistFilter,
    ScrapeTask,
    SourceId,
    TaskKind,
    TaskStatus,
)
from uyecat.domain.ports import (
    ProgressReporter,
    UnitOfWork,
    UnitOfWorkFactory,
)
from uyemanager.app.queries import (
    CostEstimate,
    requests_per_artist,
)

log = structlog.get_logger(__name__)

DEFAULT_STALE_AFTER = timedelta(days=30)

# The task kinds `--from` can name. A label scrape is not among them.
ALL_SOURCES: tuple[TaskKind, ...] = (
    TaskKind.followed_artists,
    TaskKind.saved_tracks,
    TaskKind.saved_albums,
    TaskKind.my_playlists,
    TaskKind.playlist,
    TaskKind.artist_catalog,
)


class DeepenSource(StrEnum):
    """Where the artists to deepen were first seen. Names the task kind that saw them."""

    followed = "followed"
    saved_tracks = "saved-tracks"
    saved_albums = "saved-albums"
    playlists = "playlists"
    artists = "artists"
    all = "all"

    @property
    def kinds(self) -> tuple[TaskKind, ...]:
        return _KINDS[self]


_KINDS: dict[DeepenSource, tuple[TaskKind, ...]] = {
    DeepenSource.followed: (TaskKind.followed_artists,),
    DeepenSource.saved_tracks: (TaskKind.saved_tracks,),
    DeepenSource.saved_albums: (TaskKind.saved_albums,),
    DeepenSource.playlists: (TaskKind.my_playlists, TaskKind.playlist),
    DeepenSource.artists: (TaskKind.artist_catalog,),
    DeepenSource.all: ALL_SOURCES,
}


def kinds_for(sources: Sequence[DeepenSource]) -> tuple[TaskKind, ...]:
    """Flatten the chosen sources into the task kinds to select on, without duplicates."""
    chosen = {kind for source in sources for kind in source.kinds}
    return tuple(kind for kind in ALL_SOURCES if kind in chosen)


@dataclass(frozen=True, slots=True)
class DeepenRequest:
    sources: tuple[TaskKind, ...] = ALL_SOURCES
    scope: DeepScope = DeepScope.primary
    # Artists fetched more recently than this are left alone. Zero refreshes everyone.
    stale_after: timedelta = DEFAULT_STALE_AFTER
    market: str | None = None
    include_groups: tuple[AlbumGroup, ...] = (AlbumGroup.album, AlbumGroup.single)
    fetch_tracks: bool = True
    # Off where `ScrapeRequest` has it on. The per-track read buys ISRC and popularity and
    # costs five times the rest of an album put together, which at this scale is weeks of
    # quota.
    fetch_full_tracks: bool = False
    store_raw_payloads: bool = True
    dry_run: bool = False
    # Only artists who are in one of these playlists now, besides having been seen by `sources`.
    playlists: PlaylistFilter | None = None
    # Albums stored in full since then are not fetched again. By default that is what
    # `stale_after` gives; with an old date and `stale_after` at zero, every artist is asked for
    # new releases, and only those are read.
    albums_fresh_since: datetime | None = None

    @property
    def profile(self) -> CatalogProfile:
        return CatalogProfile(
            self.market, self.include_groups, self.fetch_tracks, self.fetch_full_tracks
        )


@dataclass(frozen=True, slots=True)
class DeepenReport:
    task_id: UUID
    status: TaskStatus
    started_at: datetime
    candidates: int
    estimate: CostEstimate
    finished_at: datetime | None = None
    counters: dict[str, int] = field(default_factory=dict)
    attempt_counters: dict[str, int] = field(default_factory=dict)
    child_task_ids: tuple[UUID, ...] = ()
    stop_reason: StopReason | None = None
    error: str | None = None
    # Of a failed run: trying again later may help, as `ScraperError.transient` says.
    transient: bool = False
    dry_run: bool = False
    # `--stale-after 0`: the same command would walk everyone again, only the task remembers whom
    # it has walked.
    refreshes_all: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "task_id": str(self.task_id),
            "status": self.status.value,
            "started_at": self.started_at.isoformat(),
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "candidates": self.candidates,
            "albums_per_artist": self.estimate.albums_per_artist,
            "estimated_requests": self.estimate.requests,
            "counters": self.counters,
            "attempt_counters": self.attempt_counters,
            "child_task_ids": [str(task_id) for task_id in self.child_task_ids],
            "stop_reason": self.stop_reason.value if self.stop_reason else None,
            "error": self.error,
            "dry_run": self.dry_run,
        }


class _End(NamedTuple):
    """How an artist, or the whole walk, ended."""

    status: TaskStatus
    error: str | None = None
    transient: bool = False


class DeepenUseCase:
    """Scrapes each owed artist in full, as a child task of one deepen task.

    Each artist is its own transaction and its own task, so a run cut short by a budget,
    a signal or an exhausted quota keeps every artist it finished.
    """

    def __init__(
        self,
        scrape_artist: ScrapeArtistUseCase,
        uow_factory: UnitOfWorkFactory,
        *,
        stop: StopController | None = None,
        progress: ProgressReporter | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        rates: ReadRates = DEFAULT_READ_RATES,
    ) -> None:
        self._scrape_artist = scrape_artist
        self._uow_factory = uow_factory
        self._stop = stop or StopController()
        self._progress = progress or NullProgressReporter()
        self._clock = clock
        self._rates = rates

    async def execute(
        self, request: DeepenRequest, *, existing_task: ScrapeTask | None = None
    ) -> DeepenReport:
        stale_before = self._clock() - request.stale_after
        if existing_task is not None:
            # What this task has already done stays done, however long ago it started.
            stale_before = min(stale_before, existing_task.started_at)
        async with self._uow_factory() as uow:
            estimate = await survey(uow, request, stale_before, self._rates)
            through_id = await uow.queries.max_artist_id()
        task = existing_task or self._new_task(request, estimate.artists)
        # A task made by the job queue has not been counted yet.
        candidates = int(task.params.setdefault("candidates", estimate.artists))
        async with guard_task(self._uow_factory, task, self._clock, enabled=not request.dry_run):
            if existing_task is not None:
                reopen(task)
            if request.dry_run:
                return self._report(task, _End(TaskStatus.succeeded), Counter(), estimate, ())

            async with self._uow_factory(task.id) as uow:
                await uow.tasks.save_task(task)
                await uow.commit()

            self._progress.set_total(candidates)
            if walked := candidates - estimate.artists:
                self._progress.advance(max(0, walked))
            counters: Counter[str] = Counter()
            children: list[UUID] = []
            end = await self._walk(
                task,
                request,
                stale_before,
                through_id,
                counters=counters,
                children=children,
            )
            return await self._finish(task, end, counters, estimate, tuple(children))

    async def _walk(
        self,
        task: ScrapeTask,
        request: DeepenRequest,
        stale_before: datetime,
        through_id: int,
        *,
        counters: Counter[str],
        children: list[UUID],
    ) -> _End:
        after_id = 0
        failures = 0
        end = _End(TaskStatus.succeeded)
        while True:
            async with self._uow_factory() as uow:
                page = await uow.queries.artists_to_deepen_page(
                    sources=request.sources,
                    scope=request.scope,
                    stale_before=stale_before,
                    profile=request.profile,
                    after_id=after_id,
                    through_id=through_id,
                    limit=100,
                    playlists=request.playlists,
                )
            if not page:
                break
            for candidate in page:
                source_id = candidate.source_id
                after_id = candidate.internal_id
                if self._stop.check():
                    return _End(TaskStatus.partial)
                try:
                    end = await self._attempt(
                        task,
                        request,
                        source_id,
                        fresh_since=min(stale_before, request.albums_fresh_since or stale_before),
                        counters=counters,
                        children=children,
                    )
                except QuotaExhaustedError as exc:
                    self._stop.request(StopReason.quota, resets_at=exc.resets_at)
                    log.warning("deepen stopped on quota", artist=source_id.value)
                    return _End(TaskStatus.partial, str(exc))
                except NotAuthorizedError as exc:
                    return _End(TaskStatus.failed, str(exc), exc.transient)
                failures = failures + 1 if end.status is TaskStatus.failed else 0
                if failures == MAX_CONSECUTIVE_FAILURES:
                    error = f"{failures} artists in a row failed: {end.error}"
                    return end._replace(error=error)
                self._progress.advance()
        status = _overall(counters)
        # When every artist has failed, the last one tells why.
        return end if status is TaskStatus.failed else _End(status)

    async def _attempt(
        self,
        task: ScrapeTask,
        request: DeepenRequest,
        source_id: SourceId,
        *,
        fresh_since: datetime,
        counters: Counter[str],
        children: list[UUID],
    ) -> _End:
        """Deepen one artist and count it. Raised is only what would stop the next artist too."""
        try:
            report = await self._scrape_one(task, request, source_id, fresh_since)
        except QuotaExhaustedError, NotAuthorizedError:
            raise
        except ArtistNotFoundError:
            await self._record_missing(task, request, source_id, counters)
            self._stop.note_unit()
            return _End(TaskStatus.succeeded)
        except ScraperError as exc:
            log.warning("could not deepen artist", artist=source_id.value, error=str(exc))
            end = _End(TaskStatus.failed, str(exc), exc.transient)
        else:
            children.append(report.task_id)
            end = _End(report.status, report.error, report.transient)
            if _got_somewhere(report):
                self._stop.note_unit()
        counters["artists"] += 1
        counters[end.status.value] += 1
        async with self._uow_factory(task.id) as uow:
            await commit_progress(uow, task, counters)
        return end

    async def _record_missing(
        self,
        task: ScrapeTask,
        request: DeepenRequest,
        source_id: SourceId,
        counters: Counter[str],
    ) -> None:
        """Settle an artist the source no longer has, so that no run asks until it is stale."""
        log.warning("artist not found", artist=source_id.value)
        counters["artists_missing"] += 1
        async with self._uow_factory() as uow:
            await uow.catalog.mark_catalog_completed(source_id, request.profile, self._clock())
            await commit_progress(uow, task, counters)

    async def _scrape_one(
        self,
        task: ScrapeTask,
        request: DeepenRequest,
        source_id: SourceId,
        fresh_since: datetime,
    ) -> ScrapeReport:
        return await self._scrape_artist.execute(
            ScrapeRequest(
                reference=source_id.value,
                market=request.market,
                include_groups=request.include_groups,
                fetch_tracks=request.fetch_tracks,
                fetch_full_tracks=request.fetch_full_tracks,
                store_raw_payloads=request.store_raw_payloads,
            ),
            parent_id=task.id,
            fresh_since=fresh_since,
        )

    def _new_task(self, request: DeepenRequest, candidates: int) -> ScrapeTask:
        return ScrapeTask(
            id=uuid4(),
            kind=TaskKind.deepen,
            status=TaskStatus.running,
            started_at=self._clock(),
            target=None,
            params={
                "sources": [source.value for source in request.sources],
                "scope": request.scope.value,
                "stale_after_days": request.stale_after.days,
                "candidates": candidates,
                "market": request.market,
                "include_groups": [group.value for group in request.include_groups],
                "fetch_tracks": request.fetch_tracks,
                "fetch_full_tracks": request.fetch_full_tracks,
                "store_raw_payloads": request.store_raw_payloads,
                "dry_run": request.dry_run,
                **playlist_params(request.playlists),
                **(
                    {FRESH_SINCE: request.albums_fresh_since.isoformat()}
                    if request.albums_fresh_since
                    else {}
                ),
            },
        )

    async def _finish(
        self,
        task: ScrapeTask,
        end: _End,
        counters: Counter[str],
        estimate: CostEstimate,
        children: tuple[UUID, ...],
    ) -> DeepenReport:
        finish(task, end.status, self._clock(), end.error)
        task.attempt_counters = dict(counters)
        async with self._uow_factory(task.id) as uow:
            await uow.tasks.save_task(task)
            await uow.commit()
        return self._report(task, end, counters, estimate, children)

    def _report(
        self,
        task: ScrapeTask,
        end: _End,
        counters: Counter[str],
        estimate: CostEstimate,
        children: tuple[UUID, ...],
    ) -> DeepenReport:
        return DeepenReport(
            task_id=task.id,
            status=end.status,
            started_at=task.started_at,
            finished_at=task.finished_at,
            candidates=estimate.artists,
            estimate=estimate,
            counters=dict(task.counters),
            attempt_counters=dict(counters),
            child_task_ids=children,
            stop_reason=self._stop.check(),
            error=end.error,
            transient=end.transient,
            dry_run=bool(task.params.get("dry_run")),
            refreshes_all=task.params.get("stale_after_days") == 0,
        )


def playlist_params(playlists: PlaylistFilter | None) -> dict[str, str]:
    """Write a filter as the task params ``resume.py`` reads it back from."""
    if playlists is None:
        return {}
    named = {"playlist_owner_id": playlists.owner_id, "playlist_id": playlists.playlist_id}
    return {name: value for name, value in named.items() if value is not None}


async def survey(
    uow: UnitOfWork, request: DeepenRequest, stale_before: datetime, rates: ReadRates
) -> CostEstimate:
    """Who is owed, and what walking them would cost if they are like those already walked."""
    candidates = await uow.queries.count_artists_to_deepen(
        sources=request.sources,
        scope=request.scope,
        stale_before=stale_before,
        profile=request.profile,
        playlists=request.playlists,
    )
    shape = await uow.queries.catalog_shape(request.include_groups, page_size=rates.album_page_size)
    return CostEstimate(
        artists=candidates,
        albums_per_artist=shape.albums_per_artist,
        requests_per_artist=requests_per_artist(
            shape, rates, full_tracks=request.fetch_tracks and request.fetch_full_tracks
        ),
    )


def _got_somewhere(report: ScrapeReport) -> bool:
    """Whether the artist may use up a budget.

    One that failed, or has nothing left but albums that cannot be read, comes up in every run.
    Counted, it would keep a small budget from ever getting past it.
    """
    if report.status is TaskStatus.failed:
        return False
    counters = report.attempt_counters
    return bool(counters.get("albums")) or not counters.get("albums_failed")


def _overall(counters: Counter[str]) -> TaskStatus:
    if counters["failed"] and counters["failed"] == counters["artists"]:
        return TaskStatus.failed
    if counters["partial"] or counters["failed"]:
        return TaskStatus.partial
    return TaskStatus.succeeded
