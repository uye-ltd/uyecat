"""Reviewing suggested matches and recording the user's word on them. Offline.

Nothing here changes the catalog: a decision takes effect when ``catalog build`` runs next.

Discogs data is described only where the caller asks for it, which the web interface alone does.
"""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from itertools import product

from uyecat.domain.errors import (
    InvalidSourceKeyError,
    UnknownSourceKeyError,
)
from uyemanager.domain.catalog import (
    CatalogKind,
    CatalogSource,
    Decision,
    DecisionChange,
    MatchDecision,
    PendingPair,
    SourceInfo,
    SourceKey,
)
from uyemanager.domain.catalog_ports import (
    CatalogUnitOfWorkFactory,
    DecisionRepository,
)
from uyemanager.domain.source_keys import (
    format_source_key,
    key_form,
    parse_source_key,
    source_url,
    spellings,
)


@dataclass(frozen=True, slots=True)
class ReviewSide:
    """One half of a pair. Without ``info`` only its key and link are shown."""

    key: SourceKey
    url: str | None
    info: SourceInfo | None = None

    def as_dict(self) -> dict[str, object]:
        shown: dict[str, object] = {"key": format_source_key(self.key), "url": self.url}
        if self.info:
            shown |= {"name": self.info.name, "artists": self.info.artists, "year": self.info.year}
        return shown


@dataclass(frozen=True, slots=True)
class ReviewItem:
    pair: PendingPair
    first: ReviewSide
    second: ReviewSide

    def as_dict(self) -> dict[str, object]:
        return {
            "kind": self.pair.kind.value,
            "method": self.pair.method.value,
            "confidence": self.pair.confidence,
            "first": self.first.as_dict(),
            "second": self.second.as_dict(),
        }


@dataclass(frozen=True, slots=True)
class ReviewReport:
    total: int
    items: Sequence[ReviewItem]
    next_cursor: str | None = None

    def as_dict(self) -> dict[str, object]:
        return {"total": self.total, "pairs": [item.as_dict() for item in self.items]}


@dataclass(frozen=True, slots=True)
class DecisionReport:
    """``decision`` is ``None`` when one was removed."""

    kind: CatalogKind
    first: SourceKey
    second: SourceKey
    change: DecisionChange
    decision: Decision | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind.value,
            "first": format_source_key(self.first),
            "second": format_source_key(self.second),
            "decision": self.decision.value if self.decision else None,
            "change": self.change.value,
        }


class ReviewMatchesUseCase:
    """The suggestions of the last build that wait for the user.

    With *discogs* the Discogs side is described as well, which only the web interface may show.
    """

    def __init__(self, uow_factory: CatalogUnitOfWorkFactory, *, discogs: bool = False) -> None:
        self._uow_factory = uow_factory
        self._discogs = discogs

    async def execute(
        self, kind: CatalogKind | None, limit: int, cursor: str | None = None
    ) -> ReviewReport:
        async with self._uow_factory() as uow:
            total, pairs, following = await uow.decisions.pending(kind, limit, cursor)
            sides = await _describe(
                uow.decisions,
                [(p.kind, key) for p in pairs for key in (p.first, p.second)],
                discogs=self._discogs,
            )
        return ReviewReport(
            total,
            [ReviewItem(p, sides[p.kind, p.first], sides[p.kind, p.second]) for p in pairs],
            following,
        )


@dataclass(frozen=True, slots=True)
class DecidedItem:
    kind: CatalogKind
    first: ReviewSide
    second: ReviewSide
    decision: Decision
    decided_at: datetime
    applied: bool


@dataclass(frozen=True, slots=True)
class DecidedPage:
    items: Sequence[DecidedItem]
    next_cursor: str | None = None


class ListDecisionsUseCase:
    """What the user has decided, the latest first, described for the web interface."""

    def __init__(self, uow_factory: CatalogUnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(
        self, kind: CatalogKind | None, limit: int, cursor: str | None = None
    ) -> DecidedPage:
        async with self._uow_factory() as uow:
            stored, following = await uow.decisions.decided(kind, limit, cursor)
            decisions = [item.decision for item in stored]
            sides = await _describe(
                uow.decisions,
                [(d.kind, key) for d in decisions for key in (d.left, d.right)],
                discogs=True,
            )
        return DecidedPage(
            [
                DecidedItem(
                    d.kind,
                    sides[d.kind, d.left],
                    sides[d.kind, d.right],
                    d.decision,
                    item.decided_at,
                    item.applied,
                )
                for item, d in zip(stored, decisions, strict=True)
            ],
            following,
        )


async def _describe(
    decisions: DecisionRepository,
    keys: Sequence[tuple[CatalogKind, SourceKey]],
    *,
    discogs: bool,
) -> dict[tuple[CatalogKind, SourceKey], ReviewSide]:
    wanted: defaultdict[CatalogKind, set[SourceKey]] = defaultdict(set)
    for kind, key in keys:
        wanted[kind].add(key)
    sides: dict[tuple[CatalogKind, SourceKey], ReviewSide] = {}
    for kind, found in wanted.items():
        others = {key for key in found if key.source is not CatalogSource.discogs}
        known = dict(await decisions.describe(kind, others))
        if discogs:
            known |= await decisions.describe_discogs(kind, found - others)
        for key in found:
            info = known.get(key)
            url = (info.url if info else None) or source_url(kind, key)
            sides[kind, key] = ReviewSide(key, url, info)
    return sides


class DecideMatchUseCase:
    def __init__(self, uow_factory: CatalogUnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def decide(
        self, kind: CatalogKind, first: str, second: str, decision: Decision
    ) -> DecisionReport:
        """Record that two source entities are the same, or are not.

        Raises:
            InvalidSourceKeyError: a key is malformed, or both name one entity.
            UnknownSourceKeyError: nothing stored has that key.
        """
        a, b = parse_source_key(kind, first), parse_source_key(kind, second)
        async with self._uow_factory() as uow:
            a = await self._find(uow.decisions, kind, a)
            b = await self._find(uow.decisions, kind, b)
            if a == b:
                raise InvalidSourceKeyError("both keys name the same entity")
            change = await uow.decisions.save(MatchDecision.of(kind, a, b, decision))
            await uow.commit()
        return DecisionReport(kind, a, b, change, decision)

    async def undecide(self, kind: CatalogKind, first: str, second: str) -> DecisionReport:
        """Forget a decision. The entities need not exist any more.

        Raises:
            InvalidSourceKeyError: a key is malformed.
        """
        a, b = parse_source_key(kind, first), parse_source_key(kind, second)
        async with self._uow_factory() as uow:
            for left, right in product(spellings(kind, a), spellings(kind, b)):
                if await uow.decisions.remove(kind, left, right):
                    await uow.commit()
                    return DecisionReport(kind, left, right, DecisionChange.removed)
        return DecisionReport(kind, a, b, DecisionChange.absent)

    async def _find(
        self, decisions: DecisionRepository, kind: CatalogKind, key: SourceKey
    ) -> SourceKey:
        for candidate in spellings(kind, key):
            if await decisions.exists(kind, candidate):
                return candidate
        raise UnknownSourceKeyError(
            f"no {kind.value} {format_source_key(key)!r} among the collected"
            f" {key.source.value} data (keys look like {key_form(kind, key.source)})"
        )
