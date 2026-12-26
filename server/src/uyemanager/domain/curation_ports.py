"""Ports of the user's own data."""

from collections.abc import Callable
from types import TracebackType
from typing import Protocol, Self

from uyemanager.domain.curation import (
    CurationKind,
    OwnChange,
    OwnData,
    OwnSummary,
)


class CurationRepository(Protocol):
    """Each method but ``summary`` is ``None`` when the catalog has no such entry."""

    async def show(self, kind: CurationKind, entry_id: int) -> OwnData | None: ...

    async def change(
        self, kind: CurationKind, entry_id: int, change: OwnChange
    ) -> OwnData | None: ...

    async def add_tag(self, kind: CurationKind, entry_id: int, tag: str) -> OwnData | None: ...

    async def remove_tag(self, kind: CurationKind, entry_id: int, tag: str) -> OwnData | None: ...

    async def summary(self) -> OwnSummary: ...


class CurationUnitOfWork(Protocol):
    @property
    def curation(self) -> CurationRepository: ...

    async def commit(self) -> None: ...

    async def __aenter__(self) -> Self: ...

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...


CurationUnitOfWorkFactory = Callable[[], CurationUnitOfWork]
