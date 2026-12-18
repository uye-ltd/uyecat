"""Rebuild the unified catalog from what the sources have stored. Offline.

One transaction: read the sources, decide, replace the catalog, commit. Until the commit
everyone sees the previous catalog, and a failure or an interruption leaves it in place.

**Scale.** Everything but the write is done in memory, with slim records: titles, names, years,
barcodes and ids, no tracks or texts. Time and memory grow linearly with the releases; nothing
compares all pairs (see ``domain/resolution.py``). Track credits, the largest source table,
are never loaded: appearances are derived by the store, in SQL.
"""

import asyncio
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field

import structlog

from spotify_scraper.app.catalog_content import (
    Numbered,
    assign_ids,
    build_content,
    group_members,
)
from spotify_scraper.app.stop import StopController
from spotify_scraper.domain.catalog import (
    CatalogContent,
    CatalogKind,
    CreditRole,
    LinkStatus,
    MatchMethod,
    SourceKey,
    SourceSnapshot,
)
from spotify_scraper.domain.catalog_ports import CatalogStore, CatalogUnitOfWorkFactory
from spotify_scraper.domain.errors import CatalogBuildError
from spotify_scraper.domain.resolution import Resolution, resolve

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class CatalogBuildReport:
    """Counters only: nothing taken from a source is shown."""

    counters: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {"counters": dict(self.counters)}


class BuildCatalogUseCase:
    def __init__(
        self, uow_factory: CatalogUnitOfWorkFactory, *, stop: StopController | None = None
    ) -> None:
        self._uow_factory = uow_factory
        self._stop = stop or StopController()

    async def execute(self) -> CatalogBuildReport:
        """Rebuild the catalog.

        Raises:
            CatalogBuildError: another build is running, or this one was interrupted.
        """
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
        return CatalogBuildReport(counters)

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
            raise CatalogBuildError("stopped on request; the previous catalog is unchanged")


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
