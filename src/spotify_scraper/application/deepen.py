"""Walks the full catalogue of artists the library sweeps only glimpsed.

Deepening is separated from sweeping because the two have nothing in common but their
input. A sweep is minutes; deepening every artist behind it is tens of thousands of
requests and days of quota. Tying them to one flag meant every attempt at the slow half
paid for the fast half again.

Which artists are owed is answered by a query over provenance rather than by a list
carried out of the sweep, so this can run days later, from any source, in slices.
"""

from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

import structlog

from spotify_scraper.application.dto import ScrapeReport, ScrapeRequest
from spotify_scraper.application.progress import NullProgressReporter
from spotify_scraper.application.queries import (
    REQUESTS_PER_ALBUM,
    REQUESTS_PER_ALBUM_WITH_TRACKS,
    CostEstimate,
)
from spotify_scraper.application.quota import remember
from spotify_scraper.application.scrape_artist import ScrapeArtistUseCase
from spotify_scraper.application.stop import StopController, StopReason
from spotify_scraper.domain.errors import QuotaExhaustedError, ScraperError
from spotify_scraper.domain.models import (
    AlbumGroup,
    DeepScope,
    ScrapeTask,
    SourceId,
    TaskKind,
    TaskStatus,
)
from spotify_scraper.domain.ports import ProgressReporter, UnitOfWorkFactory

log = structlog.get_logger(__name__)

DEFAULT_STALE_AFTER = timedelta(days=30)

# Every task kind that can put an artist in front of us.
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
    # costs twenty times the rest of an album put together; at this scale that is the
    # difference between a run of thousands of requests and one of millions.
    fetch_full_tracks: bool = False
    store_raw_payloads: bool = True
    dry_run: bool = False


@dataclass(frozen=True, slots=True)
class DeepenReport:
    task_id: UUID
    status: TaskStatus
    started_at: datetime
    candidates: int
    estimate: CostEstimate
    finished_at: datetime | None = None
    counters: dict[str, int] = field(default_factory=dict)
    child_task_ids: tuple[UUID, ...] = ()
    stop_reason: StopReason | None = None
    error: str | None = None
    dry_run: bool = False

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
            "child_task_ids": [str(task_id) for task_id in self.child_task_ids],
            "stop_reason": self.stop_reason.value if self.stop_reason else None,
            "error": self.error,
            "dry_run": self.dry_run,
        }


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
    ) -> None:
        self._scrape_artist = scrape_artist
        self._uow_factory = uow_factory
        self._stop = stop or StopController()
        self._progress = progress or NullProgressReporter()
        self._clock = clock

    async def execute(
        self, request: DeepenRequest, *, existing_task: ScrapeTask | None = None
    ) -> DeepenReport:
        candidates, estimate = await self._survey(request)
        task = existing_task or self._new_task(request, len(candidates))
        if existing_task is not None:
            _resume(task)
        if request.dry_run:
            return self._report(task, TaskStatus.succeeded, Counter(), estimate, ())

        async with self._uow_factory(task.id) as uow:
            await uow.catalog.save_task(task)
            await uow.commit()

        counters: Counter[str] = Counter(task.counters)
        children: list[UUID] = []
        status, error = await self._walk(task, request, candidates, counters, children)
        return await self._finish(task, status, counters, estimate, tuple(children), error=error)

    async def _survey(self, request: DeepenRequest) -> tuple[list[SourceId], CostEstimate]:
        """Who is owed, and what walking them would cost at the rate already observed."""
        async with self._uow_factory() as uow:
            candidates = await uow.catalog.artists_to_deepen(
                sources=request.sources,
                scope=request.scope,
                stale_before=self._clock() - request.stale_after,
            )
            shape = await uow.catalog.catalog_shape()
        return candidates, CostEstimate(
            artists=len(candidates),
            albums_per_artist=shape.albums_per_artist,
            requests_per_album=(
                REQUESTS_PER_ALBUM_WITH_TRACKS if request.fetch_full_tracks else REQUESTS_PER_ALBUM
            ),
        )

    async def _walk(
        self,
        task: ScrapeTask,
        request: DeepenRequest,
        candidates: Sequence[SourceId],
        counters: Counter[str],
        children: list[UUID],
    ) -> tuple[TaskStatus, str | None]:
        self._progress.set_total(len(candidates))
        for source_id in candidates:
            if self._stop.check():
                return TaskStatus.partial, None
            try:
                report = await self._scrape_one(task, request, source_id)
            except QuotaExhaustedError as exc:
                self._stop.request(StopReason.quota)
                log.warning("deepen stopped on quota", artist=source_id.value)
                await remember(self._uow_factory, exc)
                return TaskStatus.partial, str(exc)
            except ScraperError as exc:
                log.exception("deepen failed", artist=source_id.value)
                return TaskStatus.failed, str(exc)
            children.append(report.task_id)
            counters["artists"] += 1
            counters[report.status.value] += 1
            self._progress.advance()
            self._stop.note_unit()
        return TaskStatus.succeeded, None

    async def _scrape_one(
        self,
        task: ScrapeTask,
        request: DeepenRequest,
        source_id: SourceId,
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
            },
        )

    async def _finish(
        self,
        task: ScrapeTask,
        status: TaskStatus,
        counters: Counter[str],
        estimate: CostEstimate,
        children: tuple[UUID, ...],
        *,
        error: str | None = None,
    ) -> DeepenReport:
        task.status = status
        task.error = error
        task.counters = dict(counters)
        task.finished_at = self._clock()
        async with self._uow_factory(task.id) as uow:
            await uow.catalog.save_task(task)
            await uow.commit()
        return self._report(task, status, counters, estimate, children, error=error)

    def _report(
        self,
        task: ScrapeTask,
        status: TaskStatus,
        counters: Counter[str],
        estimate: CostEstimate,
        children: tuple[UUID, ...],
        *,
        error: str | None = None,
    ) -> DeepenReport:
        return DeepenReport(
            task_id=task.id,
            status=status,
            started_at=task.started_at,
            finished_at=task.finished_at,
            candidates=estimate.artists,
            estimate=estimate,
            counters=dict(counters),
            child_task_ids=children,
            stop_reason=self._stop.check(),
            error=error,
            dry_run=bool(task.params.get("dry_run")),
        )


def _resume(task: ScrapeTask) -> None:
    task.status = TaskStatus.running
    task.finished_at = None
    task.error = None
