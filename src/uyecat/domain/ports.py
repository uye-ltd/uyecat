"""Protocols the application layer depends on. Implementations live in ``infra``."""

from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from types import TracebackType
from typing import Protocol, Self, runtime_checkable
from uuid import UUID

from uyecat.domain.harvest import Derived
from uyecat.domain.models import (
    DEFAULT_CATALOG_PROFILE,
    Album,
    AlbumGroup,
    AlbumProfile,
    Artist,
    ArtistAlbumLink,
    ArtistCandidate,
    ArtistCredit,
    CatalogProfile,
    CatalogShape,
    CompletedAlbum,
    DataSource,
    DeepScope,
    EntityLink,
    EntityType,
    Fetched,
    LibraryStatus,
    Playlist,
    PlaylistTrack,
    RateLimit,
    RawCursor,
    RawPayload,
    ReleaseSummary,
    SavedItem,
    ScrapeTask,
    SearchPage,
    SourceEntityLink,
    SourceId,
    TaskKind,
    TaskListFilter,
    TaskSource,
    Track,
)


@runtime_checkable
class CatalogGateway(Protocol):
    """Read-only access to the upstream music catalog."""

    async def search_artists(self, query: str, limit: int) -> list[Artist]: ...

    async def get_artist(self, artist_id: str) -> Fetched[Artist]: ...

    def iter_artist_albums(
        self,
        artist_id: str,
        include_groups: Sequence[AlbumGroup],
    ) -> AsyncIterator[ArtistAlbumLink]: ...

    def iter_label_albums(
        self,
        label: str,
        *,
        years: tuple[int, int] | None = None,
    ) -> AsyncIterator[SearchPage]: ...

    async def get_albums(self, album_ids: Sequence[str]) -> list[Fetched[Album]]: ...

    def iter_album_tracks(self, album_id: str) -> AsyncIterator[Fetched[Track]]: ...

    async def get_tracks(self, track_ids: Sequence[str]) -> list[Fetched[Track]]: ...


@runtime_checkable
class LibraryGateway(Protocol):
    """Reads the signed-in user's own library. Requires user authorization."""

    async def current_user_id(self) -> str: ...

    def iter_followed_artists(self) -> AsyncIterator[Fetched[Artist]]: ...

    def iter_saved_tracks(self) -> AsyncIterator[SavedItem[Track]]: ...

    def iter_saved_albums(self) -> AsyncIterator[SavedItem[Album]]: ...

    def iter_my_playlists(self) -> AsyncIterator[Fetched[Playlist]]: ...

    async def get_playlist(self, playlist_id: str) -> Fetched[Playlist]: ...

    def iter_playlist_items(self, playlist_id: str) -> AsyncIterator[PlaylistTrack]: ...


@runtime_checkable
class CatalogRepository(Protocol):
    """Idempotent persistence of catalog entities."""

    async def upsert_artists(self, artists: Sequence[Artist]) -> None: ...

    async def upsert_artist_credits(self, artist_credits: Sequence[ArtistCredit]) -> None: ...

    async def upsert_albums(self, albums: Sequence[Album]) -> None: ...

    async def upsert_album_stubs(self, albums: Sequence[Album]) -> None: ...

    async def upsert_artist_album_links(self, links: Sequence[ArtistAlbumLink]) -> None: ...

    async def upsert_tracks(self, tracks: Sequence[Track]) -> None: ...

    async def upsert_playlists(self, playlists: Sequence[Playlist]) -> None: ...

    async def replace_playlist_tracks(
        self,
        playlist: SourceId,
        entries: Sequence[PlaylistTrack],
    ) -> None: ...

    async def mark_playlist_items_fetched(
        self,
        playlist: SourceId,
        snapshot_id: str | None,
        fetched_at: datetime,
    ) -> None: ...

    async def mark_catalog_completed(
        self, artist: SourceId, profile: CatalogProfile, completed_at: datetime
    ) -> None: ...

    async def mark_albums_completed(
        self, albums: Sequence[SourceId], profile: AlbumProfile, completed_at: datetime
    ) -> None: ...


@runtime_checkable
class TaskRepository(Protocol):
    async def save_task(self, task: ScrapeTask) -> None: ...

    async def recent_tasks(self, limit: int) -> list[ScrapeTask]: ...

    async def list_tasks(
        self, filters: TaskListFilter, *, limit: int, offset: int
    ) -> tuple[list[ScrapeTask], int]: ...

    async def child_tasks(self, task_id: UUID) -> list[ScrapeTask]: ...

    async def get_task(self, task_id: UUID) -> ScrapeTask | None: ...


@runtime_checkable
class TaskUnitOfWork(Protocol):
    """What the task lifecycle needs of any unit of work, whatever source it belongs to."""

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


TaskUnitOfWorkFactory = Callable[[], TaskUnitOfWork]


@runtime_checkable
class SourceProvenance(Protocol):
    """Which task saw which entity, for a source keyed by its own numeric ids."""

    async def link_entities(self, task_id: UUID, links: Sequence[SourceEntityLink]) -> None:
        """Record the links. They accumulate, and a role only ever gets more specific."""
        ...


@runtime_checkable
class ProvenanceRepository(Protocol):
    async def link_entities(
        self,
        task_id: UUID,
        entity_type: EntityType,
        links: Sequence[EntityLink],
    ) -> None: ...

    async def link_stored_albums(self, task_id: UUID, albums: Sequence[SourceId]) -> None:
        """Link stored albums with their tracks and credits, as writing them again would."""
        ...

    async def task_entity_counts(
        self, task_id: UUID, source: TaskSource = TaskSource.spotify
    ) -> dict[str, int]:
        """Count a task's links per entity type, in the schema of the task's source."""
        ...

    async def tasks_for_entity(
        self,
        entity_type: EntityType,
        source_id: SourceId,
    ) -> list[ScrapeTask]: ...


@runtime_checkable
class RawPayloadRepository(Protocol):
    async def upsert_raw_payloads(self, payloads: Sequence[RawPayload]) -> None: ...

    async def max_raw_payload_id(self) -> int: ...

    async def raw_payload_page(
        self, *, after: RawCursor | None, through_id: int, endpoint: str | None, limit: int
    ) -> list[RawPayload]: ...


@runtime_checkable
class QuotaRepository(Protocol):
    async def record_rate_limit(self, limit: RateLimit) -> None: ...

    async def rate_limits(self) -> list[RateLimit]: ...


@runtime_checkable
class CatalogQueries(Protocol):
    async def playlist_item_snapshots(self, *, since: datetime | None = None) -> dict[str, str]:
        """Map playlists to the snapshot stored, of those read no earlier than *since* if given."""
        ...

    async def get_artist(self, source_id: SourceId) -> Artist | None: ...

    async def find_artists_by_name(self, name: str, limit: int) -> list[Artist]: ...

    async def artist_album_links(
        self, artist_id: int, source: DataSource = DataSource.spotify
    ) -> list[ArtistAlbumLink]: ...

    async def artist_releases(
        self, artist_id: int, source: DataSource = DataSource.spotify
    ) -> list[ReleaseSummary]: ...

    async def completed_albums(
        self, albums: Sequence[SourceId], profile: AlbumProfile, since: datetime
    ) -> list[CompletedAlbum]:
        """Return those of *albums* stored as fully as *profile* asks, no earlier than *since*."""
        ...

    async def artists_to_deepen(
        self,
        *,
        sources: Sequence[TaskKind],
        scope: DeepScope,
        stale_before: datetime,
        profile: CatalogProfile = DEFAULT_CATALOG_PROFILE,
    ) -> list[SourceId]: ...

    async def catalog_shape(
        self, include_groups: Sequence[AlbumGroup], *, page_size: int
    ) -> CatalogShape:
        """Measure the walks done, counting *include_groups* only, in pages of *page_size*."""
        ...

    async def count_artists_to_deepen(
        self,
        *,
        sources: Sequence[TaskKind],
        scope: DeepScope,
        stale_before: datetime,
        profile: CatalogProfile = DEFAULT_CATALOG_PROFILE,
    ) -> int: ...

    async def artists_to_deepen_page(
        self,
        *,
        sources: Sequence[TaskKind],
        scope: DeepScope,
        stale_before: datetime,
        profile: CatalogProfile,
        after_id: int,
        through_id: int,
        limit: int,
    ) -> list[ArtistCandidate]: ...

    async def max_artist_id(self) -> int: ...

    async def library_status(self) -> LibraryStatus: ...

    async def table_counts(self) -> dict[str, int]: ...


@runtime_checkable
class UnitOfWork(Protocol):
    """Transaction boundary exposing the catalog repository."""

    catalog: CatalogRepository
    queries: CatalogQueries
    quotas: QuotaRepository
    payloads: RawPayloadRepository
    provenance: ProvenanceRepository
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


class UnitOfWorkFactory(Protocol):
    """Opens a unit of work, optionally scoped to the task that owns the writes."""

    def __call__(self, task_id: UUID | None = None) -> UnitOfWork: ...


@runtime_checkable
class RequestMeter(Protocol):
    """How many upstream requests a run has spent. Lets budgets stay out of infrastructure."""

    @property
    def request_count(self) -> int: ...


@runtime_checkable
class ProgressReporter(Protocol):
    """Minimal progress sink, so the application layer stays free of any UI library."""

    def set_total(self, total: int) -> None: ...

    def advance(self, step: int = 1) -> None: ...


class PayloadDecoder(Protocol):
    def decode(self, payload: RawPayload) -> Derived | None: ...


@dataclass(frozen=True, slots=True)
class Kept:
    """How many rows a reset carried across."""

    logins: int = 0
    decisions: int = 0


class ResetStash(Protocol):
    """Keeps what cannot be collected again while the schemas are dropped and recreated."""

    async def stash(self) -> None:
        """Copy logins and match decisions to a safe place. Tables may not exist yet."""
        ...

    async def restore(self) -> Kept:
        """Put the copy back where rows are missing, and drop it. Keeps it on any failure."""
        ...
