"""Ports of the catalog: its build, and the decisions that steer it."""

from collections.abc import AsyncGenerator, Callable, Iterable, Mapping, Sequence
from datetime import datetime
from types import TracebackType
from typing import Protocol, Self

from uyecat.domain.ports import (
    TaskRepository,
)
from uyemanager.domain.catalog import (
    BuildState,
    CatalogContent,
    CatalogKind,
    DecisionChange,
    MatchDecision,
    PendingPair,
    SourceInfo,
    SourceKey,
    SourceSnapshot,
    StoredDecision,
    TrackAssignment,
    TrackClaim,
    TrackRelease,
)
from uyemanager.domain.track_matching import (
    TrackRecord,
)


class CatalogStore(Protocol):
    """Reads the source schemas, never writes them; brings the catalog up to date."""

    async def lock(self) -> None:
        """Become the only build, or raise ``CatalogBusyError``.

        Must come first: everything read afterwards is one consistent state of the database.
        """
        ...

    async def state(self) -> BuildState:
        """Say when and by which rules the catalog was built, and what has changed since.

        Needs no lock. Changes are those committed, and a build running now has not seen them all.
        """
        ...

    async def record_build(self, rules_version: int, built_at: datetime) -> None:
        """Note the build, and that everything this unit of work has seen is in the catalog."""
        ...

    async def load_snapshot(self) -> SourceSnapshot: ...

    async def load_decisions(self) -> Sequence[MatchDecision]: ...

    async def load_ids(self, kind: CatalogKind) -> Mapping[SourceKey, int]:
        """Return the catalog id each source entity has now; pending links do not count."""
        ...

    async def new_ids(self, kind: CatalogKind, count: int) -> Sequence[int]:
        """Return ids never used before, ascending."""
        ...

    async def write(self, content: CatalogContent) -> int:
        """Bring every table but the decisions and the tracks up to date.

        Only rows that differ are written, so readers never wait. Columns only one source knows
        (cover, formats, buy URL), appearance credits and ``added_at`` are found here, in the source
        schemas. Returns how many appearances there are.
        """
        ...


class TrackStore(Protocol):
    """Updates the tracks of the catalog. Reads Spotify and Bandcamp, never Discogs.

    The methods are steps, called in this order within the transaction of the build. What they
    pass to each other stays in the database, since tracks are too many to hold in memory.
    """

    async def prepare(
        self, artist_ids: Mapping[SourceKey, int], releases: Iterable[TrackRelease]
    ) -> None:
        """Gather the source tracks and find the catalog artist of each.

        Also settles the tracks that by the rules can be joined with no other.
        """
        ...

    def by_artist(self) -> AsyncGenerator[Sequence[TrackRecord]]:
        """Yield the tracks of one catalog artist at a time, those without an artist together.

        Tracks that ``prepare`` has settled are left out.
        """
        ...

    async def assign(self, assignments: Sequence[TrackAssignment]) -> None:
        """Note the recordings of some tracks. May be called while ``by_artist`` is read."""
        ...

    async def contested_ids(self) -> Sequence[TrackClaim]:
        """Return the recordings that merged or split since the last build, member by member.

        All other recordings keep the id their members had.
        """
        ...

    async def write(self, ids: Mapping[int, int], *, reuse_search: bool) -> dict[str, int]:
        """Bring the track tables up to date and return counters.

        *ids* maps the contested recordings that keep an id to it; whatever is left without one
        gets a new id. Only rows that differ are written, so readers never wait. *reuse_search*
        keeps the search column of what is still called the same, instead of computing it again.
        """
        ...

    async def count(self) -> dict[str, int]:
        """Return the counters of the tracks as they are stored, those of ``write``."""
        ...


class DecisionRepository(Protocol):
    """The user's decisions, and what is needed to make them. Never writes the catalog."""

    async def pending(
        self, kind: CatalogKind | None, limit: int, cursor: str | None = None
    ) -> tuple[int, Sequence[PendingPair], str | None]:
        """Return the number of undecided suggestions, the best *limit* of them, and a cursor.

        The cursor continues after them, and is ``None`` when there are no more.
        """
        ...

    async def decided(
        self, kind: CatalogKind | None, limit: int, cursor: str | None = None
    ) -> tuple[Sequence[StoredDecision], str | None]:
        """Return the decisions made, the latest first, and the cursor of the next ones."""
        ...

    async def describe(
        self, kind: CatalogKind, keys: Iterable[SourceKey]
    ) -> Mapping[SourceKey, SourceInfo]:
        """Describe entities for display. Discogs keys are passed over: see ``describe_discogs``."""
        ...

    async def describe_discogs(
        self, kind: CatalogKind, keys: Iterable[SourceKey]
    ) -> Mapping[SourceKey, SourceInfo]:
        """Describe Discogs entities, each with its fetch date.

        Only for the private web interface: nothing else may show stored Discogs content.
        """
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
    def tracks(self) -> TrackStore: ...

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
