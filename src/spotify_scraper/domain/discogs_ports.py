"""Narrow Discogs repository and unit-of-work protocols. Implementations live in ``infra``."""

from collections.abc import Sequence
from types import TracebackType
from typing import Protocol, Self, runtime_checkable

from spotify_scraper.domain.discogs import (
    DiscogsArtist,
    DiscogsLabel,
    DiscogsMaster,
    DiscogsRawPayload,
    DiscogsRelease,
    DiscogsTarget,
    ListedRelease,
    SyncState,
)


@runtime_checkable
class DiscogsRepository(Protocol):
    """Writes never let a stub overwrite a fetched row; a full write always replaces a stub."""

    async def upsert_artists(self, artists: Sequence[DiscogsArtist]) -> None:
        """Store artists. Rows with ``is_stub`` set are inserted only where nothing is stored."""
        ...

    async def upsert_labels(self, labels: Sequence[DiscogsLabel]) -> None:
        """Store labels, creating a stub for each parent label first."""
        ...

    async def upsert_masters(self, masters: Sequence[DiscogsMaster]) -> None: ...

    async def upsert_release(self, release: DiscogsRelease) -> None:
        """Store a fetched release and replace its children.

        Referenced artists, labels and the master are stubbed first, so a credit never
        dangles and a fetched entity is never touched.
        """
        ...

    async def record_listing_page(
        self,
        target_type: DiscogsTarget,
        target_id: int,
        releases: Sequence[ListedRelease],
        *,
        page: int,
        total_pages: int | None,
    ) -> None:
        """Link listed releases to the target (stubbing unknown ones) and advance its state.

        Done in one statement group so a run that dies cannot mark a page done without its
        releases. Completes the state when ``page`` reaches ``total_pages``.
        """
        ...

    async def unfetched_release_ids(
        self, target_type: DiscogsTarget, target_id: int, *, limit: int | None = None
    ) -> list[int]:
        """Return the listed releases of the target that are still stubs, lowest id first."""
        ...

    async def get_sync_state(
        self, target_type: DiscogsTarget, target_id: int
    ) -> SyncState | None: ...

    async def reset_sync_state(self, target_type: DiscogsTarget, target_id: int) -> None:
        """Start the listing over (``--force``): page 1, not completed."""
        ...

    async def upsert_raw_payloads(self, payloads: Sequence[DiscogsRawPayload]) -> None: ...

    async def get_artist(self, artist_id: int) -> DiscogsArtist | None: ...

    async def get_label(self, label_id: int) -> DiscogsLabel | None: ...

    async def get_master(self, master_id: int) -> DiscogsMaster | None: ...

    async def get_release(self, release_id: int) -> DiscogsRelease | None: ...


@runtime_checkable
class DiscogsUnitOfWork(Protocol):
    """Transaction boundary exposing the Discogs repository."""

    discogs: DiscogsRepository

    async def __aenter__(self) -> Self: ...

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...

    async def commit(self) -> None: ...

    async def rollback(self) -> None: ...


class DiscogsUnitOfWorkFactory(Protocol):
    def __call__(self) -> DiscogsUnitOfWork: ...
