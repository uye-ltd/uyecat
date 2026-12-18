"""Ports of the catalog: its build, and the decisions that steer it."""

from collections.abc import Callable, Iterable, Mapping, Sequence
from types import TracebackType
from typing import Protocol, Self

from spotify_scraper.domain.catalog import (
    CatalogContent,
    CatalogKind,
    DecisionChange,
    MatchDecision,
    PendingPair,
    SourceInfo,
    SourceKey,
    SourceSnapshot,
)
from spotify_scraper.domain.ports import TaskRepository


class CatalogStore(Protocol):
    """Reads the source schemas, never writes them; replaces the catalog as a whole."""

    async def lock(self) -> None:
        """Become the only build, or raise ``CatalogBusyError``.

        Must come first: everything read afterwards is one consistent state of the database.
        """
        ...

    async def load_snapshot(self) -> SourceSnapshot: ...

    async def load_decisions(self) -> Sequence[MatchDecision]: ...

    async def load_ids(self, kind: CatalogKind) -> Mapping[SourceKey, int]:
        """Return the catalog id each source entity has now; pending links do not count."""
        ...

    async def new_ids(self, kind: CatalogKind, count: int) -> Sequence[int]:
        """Return ids never used before, ascending."""
        ...

    async def replace(self, content: CatalogContent) -> int:
        """Replace every catalog table but the decisions; return how many appearances it found.

        Columns only one source knows (cover, formats, buy URL), and appearance credits, are
        copied from the source schemas here.
        """
        ...


class DecisionRepository(Protocol):
    """The user's decisions, and what is needed to make them. Never writes the catalog."""

    async def pending(
        self, kind: CatalogKind | None, limit: int
    ) -> tuple[int, Sequence[PendingPair]]:
        """Return how many undecided suggestions there are, and the best *limit* of them."""
        ...

    async def describe(
        self, kind: CatalogKind, keys: Iterable[SourceKey]
    ) -> Mapping[SourceKey, SourceInfo]:
        """Describe entities for display. Discogs keys are never described: see the docs."""
        ...

    async def exists(self, kind: CatalogKind, key: SourceKey) -> bool:
        """Whether a source has stored such an entity, in the catalog already or not."""
        ...

    async def save(self, decision: MatchDecision) -> DecisionChange:
        """Store a decision, replacing the opposite one on the same pair."""
        ...

    async def remove(self, kind: CatalogKind, first: SourceKey, second: SourceKey) -> bool:
        """Forget the decision on a pair, given in either order; say whether there was one."""
        ...


class CatalogUnitOfWork(Protocol):
    """One transaction. Nothing is visible to others before ``commit``."""

    @property
    def catalog(self) -> CatalogStore: ...

    @property
    def decisions(self) -> DecisionRepository: ...

    @property
    def tasks(self) -> TaskRepository: ...

    async def __aenter__(self) -> Self: ...

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...

    async def commit(self) -> None: ...


CatalogUnitOfWorkFactory = Callable[[], CatalogUnitOfWork]
