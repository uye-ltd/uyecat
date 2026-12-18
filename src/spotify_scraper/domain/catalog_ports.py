"""Ports of the catalog build."""

from collections.abc import Callable, Mapping, Sequence
from types import TracebackType
from typing import Protocol, Self

from spotify_scraper.domain.catalog import (
    CatalogContent,
    CatalogKind,
    MatchDecision,
    SourceKey,
    SourceSnapshot,
)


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


class CatalogUnitOfWork(Protocol):
    """One transaction. Nothing is visible to others before ``commit``."""

    @property
    def catalog(self) -> CatalogStore: ...

    async def __aenter__(self) -> Self: ...

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...

    async def commit(self) -> None: ...


CatalogUnitOfWorkFactory = Callable[[], CatalogUnitOfWork]
