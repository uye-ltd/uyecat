"""Fakes of what the interface reads and of the match decisions: they answer as told."""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from typing import Any, Self, cast

from uyemanager.domain.browse_ports import (
    BrowseUnitOfWork,
)
from uyemanager.domain.catalog import (
    CatalogKind,
    DecisionChange,
    MatchDecision,
    PendingPair,
    SourceInfo,
    SourceKey,
    StoredDecision,
)
from uyemanager.domain.curation import (
    CurationKind,
    KindCounts,
    OwnChange,
    OwnData,
    OwnSummary,
)
from uyemanager.domain.curation_ports import (
    CurationUnitOfWork,
)


class FakeBrowse:
    """Every reader in one. A method gives ``answers[name]``, raised if it is an error."""

    def __init__(self) -> None:
        self.answers: dict[str, Any] = {}
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    def uow(self) -> BrowseUnitOfWork:
        return cast("BrowseUnitOfWork", self)

    @property
    def collection(self) -> Self:
        return self

    @property
    def library(self) -> _Library:
        return _Library(self)

    @property
    def records(self) -> Self:
        return self

    @property
    def statistics(self) -> _Statistics:
        return _Statistics(self)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        pass

    def __getattr__(self, name: str) -> Any:  # noqa: ANN401
        async def answer(*args: Any) -> Any:  # noqa: ANN401
            self.calls.append((name, args))
            found = self.answers.get(name)
            if isinstance(found, Exception):
                raise found
            return found

        return answer


class _Library:
    """The library has method names of the catalog, so its answers are ``library.<name>``."""

    def __init__(self, fake: FakeBrowse) -> None:
        self._fake = fake

    def __getattr__(self, name: str) -> Any:  # noqa: ANN401
        return getattr(self._fake, f"library.{name}")


class _Statistics:
    def __init__(self, fake: FakeBrowse) -> None:
        self._fake = fake

    async def statistics(self) -> Any:  # noqa: ANN401
        return await self._fake.__getattr__("statistics")()


class FakeDecisions:
    """The entities that exist are those in ``known``."""

    def __init__(self) -> None:
        self.known: dict[SourceKey, SourceInfo] = {}
        self.suggestions: list[PendingPair] = []
        self.stored: list[StoredDecision] = []

    async def pending(
        self, kind: CatalogKind | None, limit: int, cursor: str | None = None
    ) -> tuple[int, Sequence[PendingPair], str | None]:
        found = [p for p in self.suggestions if kind in (None, p.kind)]
        return len(found), found[:limit], cursor

    async def decided(
        self,
        kind: CatalogKind | None,
        limit: int,
        cursor: str | None = None,  # noqa: ARG002
    ) -> tuple[Sequence[StoredDecision], str | None]:
        found = [item for item in self.stored if kind in (None, item.decision.kind)]
        return found[:limit], None

    async def describe(
        self,
        kind: CatalogKind,  # noqa: ARG002
        keys: Iterable[SourceKey],
    ) -> Mapping[SourceKey, SourceInfo]:
        return {key: self.known[key] for key in keys if key in self.known}

    describe_discogs = describe

    async def exists(self, kind: CatalogKind, key: SourceKey) -> bool:  # noqa: ARG002
        return key in self.known

    async def save(self, decision: MatchDecision) -> DecisionChange:  # noqa: ARG002
        return DecisionChange.recorded

    async def remove(self, kind: CatalogKind, first: SourceKey, second: SourceKey) -> bool:
        pair = {first, second}
        return any(
            item.decision.kind is kind and {item.decision.left, item.decision.right} == pair
            for item in self.stored
        )


class FakeOwn:
    """The user's data of entry 7 alone; any other entry is not in the catalog."""

    def __init__(self) -> None:
        self.data = OwnData()
        self.summed = OwnSummary((), KindCounts(), KindCounts())
        self.changes: list[OwnChange] = []

    def uow(self) -> CurationUnitOfWork:
        return cast("CurationUnitOfWork", self)

    @property
    def curation(self) -> Self:
        return self

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        pass

    async def commit(self) -> None:
        pass

    async def show(self, kind: CurationKind, entry_id: int) -> OwnData | None:  # noqa: ARG002
        return self.data if entry_id == 7 else None

    async def change(self, kind: CurationKind, entry_id: int, change: OwnChange) -> OwnData | None:
        self.changes.append(change)
        if change.note is not None:
            self.data = replace(self.data, note=change.note)
        if change.favourite is not None:
            self.data = replace(self.data, favourite=change.favourite)
        if change.hidden is not None:
            self.data = replace(self.data, hidden=change.hidden)
        return await self.show(kind, entry_id)

    async def add_tag(self, kind: CurationKind, entry_id: int, tag: str) -> OwnData | None:
        self.data = replace(self.data, tags=(*self.data.tags, tag))
        return await self.show(kind, entry_id)

    async def remove_tag(self, kind: CurationKind, entry_id: int, tag: str) -> OwnData | None:
        self.data = replace(self.data, tags=tuple(t for t in self.data.tags if t != tag))
        return await self.show(kind, entry_id)

    async def summary(self) -> OwnSummary:
        return self.summed
