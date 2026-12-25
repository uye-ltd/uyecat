"""Task-scoped provenance recording, shared by every kind of scraping task."""

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from uyecat.domain.models import (
    Album,
    AlbumProfile,
    AlbumTrackLink,
    Artist,
    ArtistAlbumLink,
    ArtistCredit,
    CatalogProfile,
    EntityLink,
    EntityType,
    Playlist,
    PlaylistTrack,
    SourceId,
    Track,
)
from uyecat.domain.ports import (
    CatalogRepository,
    ProvenanceRepository,
)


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

    def __init__(
        self, inner: CatalogRepository, task_id: UUID, provenance: ProvenanceRepository
    ) -> None:
        self._provenance = provenance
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

    async def upsert_tracks(
        self, tracks: Sequence[Track], *, links: Sequence[AlbumTrackLink] | None = None
    ) -> None:
        await self._inner.upsert_tracks(tracks, links=links)
        await self._link(EntityType.track, [track.source_id for track in tracks])

    async def upsert_playlists(self, playlists: Sequence[Playlist]) -> None:
        await self._inner.upsert_playlists(playlists)
        await self._link(EntityType.playlist, [p.source_id for p in playlists])

    async def _link(self, entity_type: EntityType, source_ids: Sequence[SourceId]) -> None:
        """Link at the weakest role.

        A use case promotes targets and members explicitly; the store never lets a
        ``discovered`` link demote a stronger one, so ordering does not matter.
        """
        await self._provenance.link_entities(
            self._task_id,
            entity_type,
            [EntityLink(source_id=source_id) for source_id in source_ids],
        )

    # --- plain delegation ---------------------------------------------------

    async def upsert_artist_album_links(self, links: Sequence[ArtistAlbumLink]) -> None:
        await self._inner.upsert_artist_album_links(links)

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

    async def mark_catalog_completed(
        self, artist: SourceId, profile: CatalogProfile, completed_at: datetime
    ) -> None:
        await self._inner.mark_catalog_completed(artist, profile, completed_at)

    async def mark_albums_completed(
        self, albums: Sequence[SourceId], profile: AlbumProfile, completed_at: datetime
    ) -> None:
        await self._inner.mark_albums_completed(albums, profile, completed_at)
