"""Rebuild the unified catalog from what the sources have stored. Offline.

One transaction: read the sources, decide, replace the catalog, commit. Until the commit
everyone sees the previous catalog, and a failure or an interruption leaves it in place.

The task that records the build is written in transactions of its own, before and after that one,
so that a build that fails is in the history although everything it did was rolled back.

**Scale.** Everything but the write is done in memory, with slim records: titles, names, years,
barcodes and ids, no tracks or texts. Time and memory grow linearly with the releases; nothing
compares all pairs (see ``domain/resolution.py``). Tracks are matched one artist at a time (see
``app/catalog_tracks.py``). Track credits, the largest source table, are never loaded:
appearances are derived by the store, in SQL.
"""

import asyncio
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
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
    update_tracks,
)
from uyemanager.domain.catalog import (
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

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class CatalogBuildReport:
    """Counters only: nothing taken from a source is shown."""

    counters: dict[str, int] = field(default_factory=dict)
    task_id: UUID | None = None

    def as_dict(self) -> dict[str, object]:
        return {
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

    async def execute(self) -> CatalogBuildReport:
        """Rebuild the catalog.

        Raises:
            CatalogBuildError: another build is running, or this one was interrupted.
        """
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
            task.counters = await self._build()
            task.attempt_counters = dict(task.counters)
            finish(task, TaskStatus.succeeded, self._clock())
            await self._save(task)
        return CatalogBuildReport(dict(task.counters), task.id)

    async def _save(self, task: ScrapeTask) -> None:
        async with self._uow_factory() as uow:
            await uow.tasks.save_task(task)
            await uow.commit()

    async def _build(self) -> dict[str, int]:
        """Replace the catalog in one transaction and count what is in it."""
        async with self._uow_factory() as uow:
            store = uow.catalog
            await store.lock()
            snapshot = await store.load_snapshot()
            decisions = await store.load_decisions()
            self._check_stop()
            log.info("catalog sources read", releases=len(snapshot.editions))
            # Off the event loop, so that Ctrl-C is still noticed.
            resolution = await asyncio.to_thread(resolve, snapshot, decisions)
            self._check_stop()
            numbered = {
                kind: await self._number(store, kind, snapshot, resolution) for kind in CatalogKind
            }
            # Before `replace`, whose lock on the other tables then lasts no longer than it must.
            tracks = await update_tracks(uow.tracks, snapshot, numbered, self._check_stop)
            content = await asyncio.to_thread(build_content, snapshot, resolution, numbered)
            self._check_stop()
            appearances = await store.replace(content)
            self._check_stop()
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
    ) -> Numbered:
        keys: Mapping[CatalogKind, Mapping[SourceKey, object]] = {
            CatalogKind.artist: snapshot.artists,
            CatalogKind.label: snapshot.labels,
            CatalogKind.group: resolution.works,
            CatalogKind.release: snapshot.editions,
        }
        clusters = group_members(keys[kind], resolution.clusters(kind))
        kept = assign_ids(clusters, await store.load_ids(kind))
        fresh = iter(await store.new_ids(kind, kept.count(None)))
        return Numbered.of(clusters, [next(fresh) if i is None else i for i in kept])

    def _check_stop(self) -> None:
        if self._stop.check():
            raise CatalogBuildStoppedError("stopped on request; the previous catalog is unchanged")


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
