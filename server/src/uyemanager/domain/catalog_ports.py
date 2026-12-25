"""Ports of the catalog: its build, and the decisions that steer it."""

from collections.abc import AsyncGenerator, Callable, Iterable, Mapping, Sequence
from types import TracebackType
from typing import Protocol, Self

from uyecat.domain.ports import (
    TaskRepository,
)
from uyemanager.domain.catalog import (
    CatalogContent,
    CatalogKind,
    DecisionChange,
    MatchDecision,
    PendingPair,
    SourceInfo,
    SourceKey,
    SourceSnapshot,
    TrackAssignment,
    TrackClaim,
    TrackRelease,
)
from uyemanager.domain.track_matching import (
    TrackRecord,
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


class TrackStore(Protocol):
    """Updates the tracks of the catalog. Reads Spotify and Bandcamp, never Discogs.

    The methods are steps, called in this order within the transaction of the build. What they
    pass to each other stays in the database, since tracks are too many to hold in memory.
    """

    async def prepare(
        self, artist_ids: Mapping[SourceKey, int], releases: Iterable[TrackRelease]
    ) -> None:
        """Gather the source tracks and find the catalog artist of each."""
        ...

    def by_artist(self) -> AsyncGenerator[Sequence[TrackRecord]]:
        """Yield the tracks of one catalog artist at a time, those without an artist together."""
        ...

    async def assign(self, assignments: Sequence[TrackAssignment]) -> None:
        """Note the recordings of some tracks. May be called while ``by_artist`` is read."""
        ...

    async def contested_ids(self) -> Sequence[TrackClaim]:
        """Return the recordings that merged or split since the last build, member by member.

        All other recordings keep the id their members had.
        """
        ...

    async def write(self, ids: Mapping[int, int]) -> dict[str, int]:
        """Bring the track tables up to date and return counters.

        *ids* maps the contested recordings that keep an id to it; whatever is left without one
        gets a new id. Only rows that differ are written, so readers never wait.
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
