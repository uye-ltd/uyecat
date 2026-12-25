"""Narrow Discogs repository and unit-of-work protocols. Implementations live in ``infra``."""

from collections.abc import Sequence
from datetime import datetime
from types import TracebackType
from typing import Protocol, Self, runtime_checkable
from uuid import UUID

from uyecat.domain.discogs import (
    DiscogsArtist,
    DiscogsEntityType,
    DiscogsFetched,
    DiscogsLabel,
    DiscogsMaster,
    DiscogsRawPayload,
    DiscogsRelease,
    DiscogsSearchHit,
    DiscogsTarget,
    ListedMaster,
    ListedRelease,
    ListingPage,
    PendingMaster,
    SyncState,
)
from uyecat.domain.ports import (
    SourceProvenance,
    TaskRepository,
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
        masters: Sequence[ListedMaster] = (),
    ) -> None:
        """Link listed releases and masters to the target and advance its state.

        Unknown ones are stubbed. Done in one statement group so a run that dies cannot mark
        a page done without its items. Completes the state when ``page`` reaches
        ``total_pages``; that means the *listing* is complete, while masters' versions and
        release fetches have their own resumable queues.
        """
        ...

    async def pending_masters(
        self, target_type: DiscogsTarget, target_id: int, *, limit: int | None = None
    ) -> list[PendingMaster]:
        """Return listed masters whose versions are not all recorded, lowest id first."""
        ...

    async def record_master_versions_page(
        self,
        target_type: DiscogsTarget,
        target_id: int,
        master_id: int,
        page: ListingPage,
        *,
        role: str = "",
    ) -> None:
        """Link one page of a master's versions to the target as listed releases.

        Advances that master's own progress in the same statement group; the last page
        completes it.
        """
        ...

    async def link_known_editions(self, target_type: DiscogsTarget, target_id: int) -> list[int]:
        """Link every stored edition of the target's masters to it; return the ones added.

        How far a master's versions are read is kept per master, so a walk passes over the pages
        that the walk of another target has read, and would miss the releases on them.
        """
        ...

    async def mark_gone(self, entity_type: DiscogsEntityType, entity_id: int) -> None:
        """Remember that Discogs answered 404 for a release or master, so it is not asked again."""
        ...

    async def unfetched_release_ids(
        self,
        target_type: DiscogsTarget,
        target_id: int,
        *,
        after_id: int = 0,
        limit: int | None = None,
    ) -> list[int]:
        """Return the listed releases still to fetch above ``after_id``, lowest id first.

        That is stubs, and after ``reset_sync_state`` also releases fetched before the reset.
        Releases recorded as gone are never returned.
        """
        ...

    async def get_sync_state(
        self, target_type: DiscogsTarget, target_id: int
    ) -> SyncState | None: ...

    async def reset_sync_state(self, target_type: DiscogsTarget, target_id: int) -> None:
        """Start the target over (``--force``).

        Page 1, not completed; its masters' versions restart; its releases become due for a
        refetch and anything recorded as gone is tried again. All of it stays resumable by a
        plain re-run.
        """
        ...

    async def refresh_listing(self, target_type: DiscogsTarget, target_id: int) -> None:
        """Read the listing and its masters' versions again (``--refresh``).

        Nothing fetched becomes due, what an earlier ``--force`` still owes stays due, and what
        is recorded as gone is not asked for.
        """
        ...

    async def upsert_raw_payloads(self, payloads: Sequence[DiscogsRawPayload]) -> None: ...

    async def max_raw_payload_id(self) -> int:
        """Return the highest stored payload id, or 0."""
        ...

    async def raw_payload_page(
        self, *, after_id: int, through_id: int, limit: int
    ) -> list[DiscogsRawPayload]:
        """Return payloads with ``after_id < row_id <= through_id``, in id order."""
        ...

    async def fetched_at(self, entity_type: DiscogsEntityType, entity_id: int) -> datetime | None:
        """When the entity was last fetched; ``None`` for a stub or an unknown id."""
        ...

    async def get_artist(self, artist_id: int) -> DiscogsArtist | None: ...

    async def get_label(self, label_id: int) -> DiscogsLabel | None: ...

    async def get_master(self, master_id: int) -> DiscogsMaster | None: ...

    async def get_release(self, release_id: int) -> DiscogsRelease | None: ...


@runtime_checkable
class DiscogsUnitOfWork(Protocol):
    """Transaction boundary exposing the Discogs repository and the task journal."""

    discogs: DiscogsRepository
    provenance: SourceProvenance
    tasks: TaskRepository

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
    """Opens a unit of work; given a task, every entity written in it is linked to that task."""

    def __call__(self, task_id: UUID | None = None) -> DiscogsUnitOfWork: ...


class DiscogsPayloadDecoder(Protocol):
    """Maps a stored response onto the entity it describes."""

    def decode(
        self, payload: DiscogsRawPayload
    ) -> DiscogsArtist | DiscogsLabel | DiscogsRelease | None:
        """Return ``None`` for a response that cannot be read."""
        ...


class DiscogsGateway(Protocol):
    """Reads Discogs and maps it onto domain entities.

    ``None`` means Discogs answered 404 for that one resource (deleted, merged, or a page past
    the end); an unknown artist or label raises instead, because the whole run is pointless.
    """

    async def get_artist(self, artist_id: int) -> DiscogsFetched[DiscogsArtist]: ...

    async def get_label(self, label_id: int) -> DiscogsFetched[DiscogsLabel]: ...

    async def get_release(self, release_id: int) -> DiscogsFetched[DiscogsRelease] | None: ...

    async def artist_releases_page(
        self, artist_id: int, page: int, *, per_page: int = 100
    ) -> ListingPage | None:
        """One page of an artist's listing: releases and masters, each with its role."""
        ...

    async def label_releases_page(
        self, label_id: int, page: int, *, per_page: int = 100
    ) -> ListingPage | None: ...

    async def master_versions_page(
        self, master_id: int, page: int, *, per_page: int = 100
    ) -> ListingPage | None:
        """One page of a master's editions, as releases (release id space)."""
        ...

    async def search(
        self, kind: DiscogsTarget, query: str, *, limit: int = 10
    ) -> list[DiscogsSearchHit]:
        """Search artists or labels live."""
        ...
