"""Task-scoped provenance recording, shared by every kind of scraping task."""

from collections.abc import AsyncIterator, Sequence
from datetime import datetime
from uuid import UUID

from spotify_scraper.domain.models import (
    Album,
    Artist,
    ArtistAlbumLink,
    ArtistCredit,
    CatalogShape,
    DeepScope,
    EntityLink,
    EntityType,
    LibraryStatus,
    Playlist,
    PlaylistTrack,
    RateLimit,
    RawPayload,
    ReleaseSummary,
    ScrapeTask,
    SourceId,
    TaskKind,
    TaskListFilter,
    Track,
)
from spotify_scraper.domain.ports import CatalogRepository


class TaskScopedCatalogRepository:
    """Links every upserted entity to the task that produced it, then delegates.

    Wrapping the port rather than editing the repository keeps the SQL layer unaware of tasks
    and makes the behaviour reusable by any future task kind at no cost: a use case that calls
    ``upsert_*`` gets provenance without knowing this class exists.

    Links accumulate. Re-scraping an entity under a new task adds a row and leaves the rows
    written by earlier tasks untouched.

    Delegation is written out rather than proxied through ``__getattr__`` so that mypy checks
    this class against ``CatalogRepository``; a method added to the port cannot be forgotten here.
    """

    def __init__(self, inner: CatalogRepository, task_id: UUID) -> None:
        self._inner = inner
        self._task_id = task_id

    # --- writes that establish provenance -----------------------------------

    async def upsert_artists(self, artists: Sequence[Artist]) -> None:
        await self._inner.upsert_artists(artists)
        await self._link(EntityType.artist, [artist.source_id for artist in artists])

    async def upsert_artist_credits(self, artist_credits: Sequence[ArtistCredit]) -> None:
        await self._inner.upsert_artist_credits(artist_credits)
        await self._link(EntityType.artist, [credit.source_id for credit in artist_credits])

    async def upsert_albums(self, albums: Sequence[Album]) -> None:
        await self._inner.upsert_albums(albums)
        await self._link(EntityType.album, [album.source_id for album in albums])

    async def upsert_album_stubs(self, albums: Sequence[Album]) -> None:
        await self._inner.upsert_album_stubs(albums)
        await self._link(EntityType.album, [album.source_id for album in albums])

    async def upsert_tracks(self, tracks: Sequence[Track]) -> None:
        await self._inner.upsert_tracks(tracks)
        await self._link(EntityType.track, [track.source_id for track in tracks])

    async def upsert_playlists(self, playlists: Sequence[Playlist]) -> None:
        await self._inner.upsert_playlists(playlists)
        await self._link(EntityType.playlist, [p.source_id for p in playlists])

    async def _link(self, entity_type: EntityType, source_ids: Sequence[SourceId]) -> None:
        """Link at the weakest role.

        A use case promotes targets and members explicitly; the store never lets a
        ``discovered`` link demote a stronger one, so ordering does not matter.
        """
        await self._inner.link_entities(
            self._task_id,
            entity_type,
            [EntityLink(source_id=source_id) for source_id in source_ids],
        )

    # --- plain delegation ---------------------------------------------------

    async def upsert_artist_album_links(self, links: Sequence[ArtistAlbumLink]) -> None:
        await self._inner.upsert_artist_album_links(links)

    async def upsert_raw_payloads(self, payloads: Sequence[RawPayload]) -> None:
        await self._inner.upsert_raw_payloads(payloads)

    def iter_raw_payloads(
        self,
        *,
        endpoint: str | None = None,
        batch_size: int = 500,
    ) -> AsyncIterator[list[RawPayload]]:
        return self._inner.iter_raw_payloads(endpoint=endpoint, batch_size=batch_size)

    async def replace_playlist_tracks(
        self,
        playlist: SourceId,
        entries: Sequence[PlaylistTrack],
    ) -> None:
        await self._inner.replace_playlist_tracks(playlist, entries)

    async def mark_playlist_items_fetched(
        self,
        playlist: SourceId,
        snapshot_id: str | None,
        fetched_at: datetime,
    ) -> None:
        await self._inner.mark_playlist_items_fetched(playlist, snapshot_id, fetched_at)

    async def playlist_item_snapshots(self) -> dict[str, str]:
        return await self._inner.playlist_item_snapshots()

    async def link_entities(
        self,
        task_id: UUID,
        entity_type: EntityType,
        links: Sequence[EntityLink],
    ) -> None:
        await self._inner.link_entities(task_id, entity_type, links)

    async def save_task(self, task: ScrapeTask) -> None:
        await self._inner.save_task(task)

    async def recent_tasks(self, limit: int) -> list[ScrapeTask]:
        return await self._inner.recent_tasks(limit)

    async def list_tasks(
        self, filters: TaskListFilter, *, limit: int, offset: int
    ) -> tuple[list[ScrapeTask], int]:
        return await self._inner.list_tasks(filters, limit=limit, offset=offset)

    async def child_tasks(self, task_id: UUID) -> list[ScrapeTask]:
        return await self._inner.child_tasks(task_id)

    async def get_task(self, task_id: UUID) -> ScrapeTask | None:
        return await self._inner.get_task(task_id)

    async def task_entity_counts(self, task_id: UUID) -> dict[str, int]:
        return await self._inner.task_entity_counts(task_id)

    async def tasks_for_entity(
        self,
        entity_type: EntityType,
        source_id: SourceId,
    ) -> list[ScrapeTask]:
        return await self._inner.tasks_for_entity(entity_type, source_id)

    async def get_artist(self, source_id: SourceId) -> Artist | None:
        return await self._inner.get_artist(source_id)

    async def find_artists_by_name(self, name: str, limit: int) -> list[Artist]:
        return await self._inner.find_artists_by_name(name, limit)

    async def artist_album_links(self, artist_id: int) -> list[ArtistAlbumLink]:
        return await self._inner.artist_album_links(artist_id)

    async def artist_releases(self, artist_id: int) -> list[ReleaseSummary]:
        return await self._inner.artist_releases(artist_id)

    async def artists_to_deepen(
        self,
        *,
        sources: Sequence[TaskKind],
        scope: DeepScope,
        stale_before: datetime,
    ) -> list[SourceId]:
        return await self._inner.artists_to_deepen(
            sources=sources, scope=scope, stale_before=stale_before
        )

    async def record_rate_limit(self, limit: RateLimit) -> None:
        await self._inner.record_rate_limit(limit)

    async def rate_limits(self) -> list[RateLimit]:
        return await self._inner.rate_limits()

    async def catalog_shape(self) -> CatalogShape:
        return await self._inner.catalog_shape()

    async def library_status(self, stale_before: datetime) -> LibraryStatus:
        return await self._inner.library_status(stale_before)

    async def table_counts(self) -> dict[str, int]:
        return await self._inner.table_counts()
