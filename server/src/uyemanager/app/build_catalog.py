"""Bring the unified catalog in line with what the sources have stored. Offline.

One transaction: read the sources, decide everything anew, write the rows that differ, commit.
Until the commit everyone reads the previous catalog, and a failure or an interruption leaves it
in place.

Nothing is done when nothing has changed since the last build (``BuildStatusUseCase``). The rules
count as a change too: see ``RULES_VERSION``.

The task that records the build is written in transactions of its own, before and after that one,
so that a build that fails is in the history although everything it did was rolled back.

**Scale.** Everything but the write is done in memory, with slim records: titles, names, years,
barcodes and ids, no tracks or texts. Time and memory grow linearly with the releases; nothing
compares all pairs (see ``domain/resolution.py``). Tracks are matched one artist at a time (see
``app/catalog_tracks.py``). Track credits, the largest source table, are never loaded:
appearances are derived by the store, in SQL.
"""

import asyncio
import gc
from collections import Counter
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Final
from uuid import UUID, uuid4

import structlog

from uyecat.app.stop import (
    StopController,
)
from uyecat.app.tasks import (
    describe_safely,
    finish,
    guard_task,
)
from uyecat.domain.errors import (
    CatalogBuildStoppedError,
)
from uyecat.domain.models import (
    ScrapeTask,
    TaskKind,
    TaskSource,
    TaskStatus,
)
from uyemanager.app.catalog_content import (
    Numbered,
    assign_ids,
    build_content,
    group_members,
)
from uyemanager.app.catalog_tracks import (
    tracks_are_due,
    update_tracks,
)
from uyemanager.domain.catalog import (
    BuildState,
    CatalogContent,
    CatalogKind,
    CreditRole,
    LinkStatus,
    MatchMethod,
    SourceKey,
    SourceSnapshot,
)
from uyemanager.domain.catalog_ports import (
    CatalogStore,
    CatalogUnitOfWorkFactory,
)
from uyemanager.domain.resolution import (
    Resolution,
    resolve,
)
from uyemanager.utils.timing import (
    log_duration,
)

log = structlog.get_logger(__name__)

# Raise it with every change of the code that makes another catalog of the same data: reading the
# sources, normalization, matching, the content and SQL of a table, the search text. The next build
# then runs although no data has changed, and computes everything it would otherwise reuse.
RULES_VERSION: Final = 1


class BuildReason(StrEnum):
    """Why a build is due. ``first`` comes alone."""

    first = "first"
    rules = "rules"
    sources = "sources"
    decisions = "decisions"


@dataclass(frozen=True, slots=True)
class BuildStatus:
    """Whether the catalog is behind what is stored. ``built_at`` is of the last good build."""

    reasons: tuple[BuildReason, ...]
    built_at: datetime | None = None

    @property
    def due(self) -> bool:
        return bool(self.reasons)

    @classmethod
    def of(cls, state: BuildState) -> BuildStatus:
        if state.rules_version is None:
            return cls((BuildReason.first,))
        reasons = {
            BuildReason.rules: state.rules_version != RULES_VERSION,
            BuildReason.sources: bool(state.changed - {BuildReason.decisions}),
            BuildReason.decisions: BuildReason.decisions in state.changed,
        }
        return cls(tuple(reason for reason, holds in reasons.items() if holds), state.built_at)


class BuildStatusUseCase:
    """Says whether a build is due. Cheap, so it may be asked often, also during a build."""

    def __init__(self, uow_factory: CatalogUnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(self) -> BuildStatus:
        async with self._uow_factory() as uow:
            return BuildStatus.of(await uow.catalog.state())


@dataclass(frozen=True, slots=True)
class CatalogBuildReport:
    """Counters only: nothing taken from a source is shown.

    A build that was not due is ``skipped``. It has no task and no counters, and ``built_at`` is
    the time of the last one.
    """

    counters: dict[str, int] = field(default_factory=dict)
    task_id: UUID | None = None
    skipped: bool = False
    built_at: datetime | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "skipped": self.skipped,
            "built_at": self.built_at.isoformat() if self.built_at else None,
            "task_id": str(self.task_id) if self.task_id else None,
            "counters": dict(self.counters),
        }


class BuildCatalogUseCase:
    def __init__(
        self,
        uow_factory: CatalogUnitOfWorkFactory,
        *,
        stop: StopController | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._uow_factory = uow_factory
        self._stop = stop or StopController()
        self._clock = clock

    async def execute(self, *, force: bool = False) -> CatalogBuildReport:
        """Build the catalog if a build is due, or in any case with *force*.

        Raises:
            CatalogBuildError: another build is running, or this one was interrupted.
        """
        if not force:
            status = await BuildStatusUseCase(self._uow_factory).execute()
            if not status.due:
                log.info("catalog build skipped, nothing has changed")
                return CatalogBuildReport(skipped=True, built_at=status.built_at)
        task = ScrapeTask(
            id=uuid4(),
            source=TaskSource.catalog,
            kind=TaskKind.catalog_build,
            status=TaskStatus.running,
            started_at=self._clock(),
        )
        async with guard_task(
            self._uow_factory,
            task,
            self._clock,
            describe=describe_safely,
            status_of=lambda exc: (
                TaskStatus.partial
                if isinstance(exc, CatalogBuildStoppedError)
                else TaskStatus.failed
            ),
        ):
            await self._save(task)
            with log_duration(log, "catalog build"):
                task.counters = await self._build(task.started_at, force=force)
            task.attempt_counters = dict(task.counters)
            finish(task, TaskStatus.succeeded, self._clock())
            await self._save(task)
        return CatalogBuildReport(dict(task.counters), task.id, built_at=task.started_at)

    async def _save(self, task: ScrapeTask) -> None:
        async with self._uow_factory() as uow:
            await uow.tasks.save_task(task)
            await uow.commit()

    async def _build(self, started_at: datetime, *, force: bool) -> dict[str, int]:
        """Update the catalog in one transaction and count what is in it."""
        async with self._uow_factory() as uow:
            store = uow.catalog
            await store.lock()
            state = await store.state()
            same_rules = state.rules_version == RULES_VERSION
            with _paused_collector():
                with log_duration(log, "read sources"):
                    snapshot = await store.load_snapshot()
                    decisions = await store.load_decisions()
                self._check_stop()
                log.info("catalog sources read", releases=len(snapshot.editions))
                with log_duration(log, "match"):
                    # Off the event loop, so that Ctrl-C is still noticed.
                    resolution = await asyncio.to_thread(resolve, snapshot, decisions)
                self._check_stop()
                with log_duration(log, "number"):
                    previous = {kind: await store.load_ids(kind) for kind in CatalogKind}
                    numbered = {
                        kind: await self._number(store, kind, snapshot, resolution, previous[kind])
                        for kind in CatalogKind
                    }
                if force or not same_rules or tracks_are_due(state, previous, numbered):
                    tracks = await update_tracks(
                        uow.tracks, snapshot, numbered, self._check_stop, reuse_search=same_rules
                    )
                else:
                    log.info("catalog tracks skipped, nothing has changed for them")
                    tracks = await uow.tracks.count()
                with log_duration(log, "make content"):
                    content = await asyncio.to_thread(build_content, snapshot, resolution, numbered)
                self._check_stop()
                appearances = await store.write(content)
            self._check_stop()
            await store.record_build(RULES_VERSION, started_at)
            await uow.commit()
        counters = _counters(content, resolution)
        counters["appearances"] = appearances + sum(
            credit.role is CreditRole.appearance for credit in content.group_artists
        )
        counters["decisions"] = len(decisions)
        return counters | tracks

    async def _number(
        self,
        store: CatalogStore,
        kind: CatalogKind,
        snapshot: SourceSnapshot,
        resolution: Resolution,
        previous: Mapping[SourceKey, int],
    ) -> Numbered:
        keys: Mapping[CatalogKind, Mapping[SourceKey, object]] = {
            CatalogKind.artist: snapshot.artists,
            CatalogKind.label: snapshot.labels,
            CatalogKind.group: resolution.works,
            CatalogKind.release: snapshot.editions,
        }
        clusters = group_members(keys[kind], resolution.clusters(kind))
        kept = assign_ids(clusters, previous)
        fresh = iter(await store.new_ids(kind, kept.count(None)))
        return Numbered.of(clusters, [next(fresh) if i is None else i for i in kept])

    def _check_stop(self) -> None:
        if self._stop.check():
            raise CatalogBuildStoppedError("stopped on request; the previous catalog is unchanged")


@contextmanager
def _paused_collector() -> Iterator[None]:
    """Keep Python from looking for garbage cycles meanwhile.

    A build holds millions of records and makes next to no cycles, so the collector would go
    through all of them time and again for nothing.
    """
    enabled = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if enabled:
            gc.enable()


def _counters(content: CatalogContent, resolution: Resolution) -> dict[str, int]:
    counters = {
        "artists": len(content.artists),
        "labels": len(content.labels),
        "groups": len(content.groups),
        "releases": len(content.releases),
        "decision_conflicts": resolution.decision_conflicts,
        "decisions_unmatched": resolution.decisions_unmatched,
    }
    for kind, links in content.links.items():
        methods = Counter(
            "pending" if link.status is LinkStatus.pending else f"linked_by_{link.method}"
            for link in links
            if link.method is not MatchMethod.origin
        )
        counters |= {f"{kind}s_{name}": count for name, count in sorted(methods.items())}
    return counters
