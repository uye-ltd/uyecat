"""SQL adapter for queries."""

from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import CompoundSelect, Select, and_, func, select

from uyecat.domain.models import (
    DEFAULT_CATALOG_PROFILE,
    AlbumGroup,
    AlbumProfile,
    AlbumType,
    Artist,
    ArtistCandidate,
    CatalogProfile,
    CatalogShape,
    CompletedAlbum,
    DataSource,
    DeepScope,
    EntityType,
    Image,
    LibraryStatus,
    PlaylistFilter,
    ReleaseSummary,
    SourceId,
    TaskEntityRole,
    TaskKind,
    TaskSource,
)
from uyemanager.domain.catalog import (
    CatalogSource,
)
from uyemanager.domain.curation import (
    CurationKind,
)
from uyemanager.infra.db import (
    mappers,
)
from uyemanager.infra.db.chunks import (
    chunked,
)
from uyemanager.infra.db.curation.links import (
    hidden_keys,
)
from uyemanager.infra.db.models import (
    AlbumArtistRow,
    AlbumCompletionRow,
    AlbumExternalIdRow,
    AlbumRow,
    AlbumTrackRow,
    ArtistAlbumRow,
    ArtistExternalIdRow,
    ArtistGenreRow,
    ArtistImageRow,
    ArtistRow,
    CatalogCompletionRow,
    GenreRow,
    PlaylistExternalIdRow,
    PlaylistRow,
    PlaylistTrackRow,
    RawPayloadRow,
    TaskEntityRow,
    TaskRow,
    TrackArtistRow,
    TrackRow,
)
from uyemanager.infra.db.repository_base import (
    SqlRepositoryBase,
)

COUNTED_TABLES = (
    ArtistRow,
    AlbumRow,
    TrackRow,
    PlaylistRow,
    RawPayloadRow,
    TaskRow,
    TaskEntityRow,
)


class SqlAlchemyCatalogQueries(SqlRepositoryBase):
    async def playlist_item_snapshots(self, *, since: datetime | None = None) -> dict[str, str]:
        """Map each playlist's provider id to the snapshot whose items are stored.

        Playlists with no marker are left out, so a caller reads their absence as "owed".
        """
        stmt = (
            select(PlaylistExternalIdRow.external_id, PlaylistRow.items_snapshot_id)
            .join(PlaylistRow, PlaylistRow.id == PlaylistExternalIdRow.playlist_id)
            .where(
                PlaylistExternalIdRow.source == DataSource.spotify,
                PlaylistRow.items_snapshot_id.is_not(None),
            )
        )
        if since is not None:
            stmt = stmt.where(PlaylistRow.items_fetched_at >= since)
        rows = (await self._session.execute(stmt)).all()
        return {row.external_id: row.items_snapshot_id for row in rows}

    async def get_artist(self, source_id: SourceId) -> Artist | None:
        keys = await self._identity.resolve(EntityType.artist, [source_id], create=False)
        internal_id = keys.get(source_id.key)
        if internal_id is None:
            return None
        row = await self._session.get(ArtistRow, internal_id)
        if row is None:
            return None
        return (await self._load_artists([row], source=source_id.source))[0]

    async def find_artists_by_name(self, name: str, limit: int) -> list[Artist]:
        stmt = (
            select(ArtistRow)
            .join(ArtistExternalIdRow, ArtistExternalIdRow.artist_id == ArtistRow.id)
            .where(
                ArtistRow.name.icontains(name, autoescape=True),
                ArtistExternalIdRow.source == DataSource.spotify,
            )
            .order_by(
                (func.lower(ArtistRow.name) == func.lower(name)).desc(),
                ArtistRow.is_stub,
                ArtistRow.name,
            )
            .limit(limit)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return await self._load_artists(rows, source=DataSource.spotify)

    async def artist_releases(
        self, artist_id: int, source: DataSource = DataSource.spotify
    ) -> list[ReleaseSummary]:
        """One row per stored release, with how many of its tracks are already persisted."""
        # Correlated, so only this artist's albums are counted and not every track there is.
        tracks_stored = (
            select(func.count()).where(AlbumTrackRow.album_id == AlbumRow.id).scalar_subquery()
        )
        stmt = (
            select(
                AlbumRow.id,
                AlbumExternalIdRow.external_id,
                AlbumRow.name,
                AlbumRow.album_type,
                ArtistAlbumRow.album_group,
                AlbumRow.release_date,
                AlbumRow.total_tracks,
                tracks_stored,
            )
            .join(ArtistAlbumRow, ArtistAlbumRow.album_id == AlbumRow.id)
            .join(AlbumExternalIdRow, AlbumExternalIdRow.album_id == AlbumRow.id)
            .join(ArtistExternalIdRow, ArtistExternalIdRow.artist_id == ArtistAlbumRow.artist_id)
            .where(
                ArtistAlbumRow.artist_id == artist_id,
                ArtistExternalIdRow.source == source,
                AlbumExternalIdRow.source == source,
            )
            .order_by(AlbumRow.release_date.desc().nullslast(), AlbumRow.name)
        )
        return [
            ReleaseSummary(
                album_id=row[0],
                album_source_id=row[1],
                name=row[2],
                album_type=AlbumType(row[3]) if row[3] else AlbumType.album,
                album_group=AlbumGroup(row[4]),
                release_date=row[5],
                total_tracks=row[6],
                tracks_stored=row[7],
                source=source,
            )
            for row in (await self._session.execute(stmt)).all()
        ]

    async def completed_albums(
        self, albums: Sequence[SourceId], profile: AlbumProfile, since: datetime
    ) -> list[CompletedAlbum]:
        keys = await self._identity.resolve(EntityType.album, albums, create=False)
        labels: dict[int, str | None] = {}
        for chunk in chunked(list(keys.values())):
            stmt = (
                select(AlbumRow.id, AlbumRow.label)
                .join(AlbumCompletionRow, AlbumCompletionRow.album_id == AlbumRow.id)
                .where(
                    AlbumRow.id.in_(chunk),
                    AlbumCompletionRow.profile.in_(profile.satisfied_by),
                    AlbumCompletionRow.completed_at >= since,
                )
            )
            labels.update((row.id, row.label) for row in (await self._session.execute(stmt)).all())
        return [
            CompletedAlbum(source_id=album, label=labels[keys[album.key]])
            for album in albums
            if keys.get(album.key) in labels
        ]

    def _owed_stmt(
        self,
        *,
        sources: Sequence[TaskKind],
        scope: DeepScope,
        stale_before: datetime,
        profile: CatalogProfile,
        playlists: PlaylistFilter | None,
    ) -> Select[tuple[int, str]]:
        """Who is owed a walk. What is counted and what is walked both come from here.

        Artists the user has hidden are left out here.
        """
        seen = self._artists_seen_by(sources, scope)
        stmt = (
            select(ArtistExternalIdRow.artist_id, ArtistExternalIdRow.external_id)
            .join(ArtistRow, ArtistRow.id == ArtistExternalIdRow.artist_id)
            .where(
                ArtistExternalIdRow.source == DataSource.spotify,
                ArtistRow.id.in_(seen),
                ArtistExternalIdRow.external_id.not_in(
                    hidden_keys(CurationKind.artist, CatalogSource.spotify)
                ),
                # A stub has never been fetched at all, so it is always owed.
                ~select(CatalogCompletionRow.artist_id)
                .where(
                    CatalogCompletionRow.artist_id == ArtistRow.id,
                    CatalogCompletionRow.source == DataSource.spotify,
                    CatalogCompletionRow.profile == profile.key,
                    CatalogCompletionRow.completed_at >= stale_before,
                )
                .exists(),
            )
        )
        if playlists is not None:
            stmt = stmt.where(ArtistRow.id.in_(self._artists_in(playlists, scope)))
        return stmt

    @staticmethod
    def _artists_in(playlists: PlaylistFilter, scope: DeepScope) -> Select[tuple[int]]:
        """Artist ids credited, as *scope* asks, on what these playlists hold now."""
        stmt = (
            select(TrackArtistRow.artist_id)
            .join(PlaylistTrackRow, PlaylistTrackRow.track_id == TrackArtistRow.track_id)
            .join(PlaylistRow, PlaylistRow.id == PlaylistTrackRow.playlist_id)
        )
        if playlists.owner_id is not None:
            stmt = stmt.where(PlaylistRow.owner_id == playlists.owner_id)
        if playlists.playlist_id is not None:
            stmt = stmt.join(
                PlaylistExternalIdRow, PlaylistExternalIdRow.playlist_id == PlaylistRow.id
            ).where(
                PlaylistExternalIdRow.source == DataSource.spotify,
                PlaylistExternalIdRow.external_id == playlists.playlist_id,
            )
        if scope is DeepScope.primary:
            stmt = stmt.where(TrackArtistRow.position == 0)
        return stmt

    async def count_artists_to_deepen(
        self,
        *,
        sources: Sequence[TaskKind],
        scope: DeepScope,
        stale_before: datetime,
        profile: CatalogProfile = DEFAULT_CATALOG_PROFILE,
        playlists: PlaylistFilter | None = None,
    ) -> int:
        if not sources:
            return 0
        owed = self._owed_stmt(
            sources=sources,
            scope=scope,
            stale_before=stale_before,
            profile=profile,
            playlists=playlists,
        ).subquery()
        return (await self._session.execute(select(func.count()).select_from(owed))).scalar_one()

    async def max_artist_id(self) -> int:
        return (
            await self._session.execute(select(func.coalesce(func.max(ArtistRow.id), 0)))
        ).scalar_one()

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
        playlists: PlaylistFilter | None = None,
    ) -> list[ArtistCandidate]:
        if not sources:
            return []
        stmt = (
            self._owed_stmt(
                sources=sources,
                scope=scope,
                stale_before=stale_before,
                profile=profile,
                playlists=playlists,
            )
            .where(
                ArtistExternalIdRow.artist_id > after_id,
                ArtistExternalIdRow.artist_id <= through_id,
            )
            .order_by(ArtistExternalIdRow.artist_id)
            .limit(limit)
        )
        rows = (await self._session.execute(stmt)).all()
        return [
            ArtistCandidate(internal_id=row.artist_id, source_id=SourceId(value=row.external_id))
            for row in rows
        ]

    def _artists_seen_by(
        self, sources: Sequence[TaskKind], scope: DeepScope
    ) -> CompoundSelect[tuple[int]]:
        """Artist ids a Spotify task of these kinds saw, narrowed to the credits of *scope*.

        Other sources share the journal, and some of the kinds, but not these entities. What a
        child task saw does not count: it was reached by deepening somebody else, and owing it
        would let every run add artists for the next one.
        """
        from_sources = and_(
            TaskRow.source == TaskSource.spotify,
            TaskRow.kind.in_(sources),
            TaskRow.parent_id.is_(None),
        )
        album_credits = (
            select(AlbumArtistRow.artist_id)
            .join(
                TaskEntityRow,
                and_(
                    TaskEntityRow.entity_type == EntityType.album,
                    TaskEntityRow.entity_id == AlbumArtistRow.album_id,
                ),
            )
            .join(TaskRow, TaskRow.id == TaskEntityRow.task_id)
            .where(from_sources)
        )
        track_credits = (
            select(TrackArtistRow.artist_id)
            .join(
                TaskEntityRow,
                and_(
                    TaskEntityRow.entity_type == EntityType.track,
                    TaskEntityRow.entity_id == TrackArtistRow.track_id,
                ),
            )
            .join(TaskRow, TaskRow.id == TaskEntityRow.task_id)
            .where(from_sources)
        )
        # An artist the task enumerated is the collection itself, not a credit on one, so
        # it belongs in either scope: `library deepen --from followed` means the artists
        # followed, whichever credits they happen to hold.
        enumerated = (
            select(TaskEntityRow.entity_id)
            .join(TaskRow, TaskRow.id == TaskEntityRow.task_id)
            .where(
                TaskEntityRow.entity_type == EntityType.artist,
                from_sources,
                TaskEntityRow.role.in_((TaskEntityRole.target, TaskEntityRole.member)),
            )
        )
        if scope is DeepScope.primary:
            album_credits = album_credits.where(AlbumArtistRow.position == 0)
            track_credits = track_credits.where(TrackArtistRow.position == 0)
        return album_credits.union(track_credits, enumerated)

    async def catalog_shape(
        self, include_groups: Sequence[AlbumGroup], *, page_size: int
    ) -> CatalogShape:
        """Size up the walks already done, in the groups that are to be walked."""
        groups = set(include_groups)
        artists = await self._scalar(select(func.count(func.distinct(ArtistAlbumRow.artist_id))))
        listed = (
            select(func.count().label("albums"))
            .where(ArtistAlbumRow.album_group.in_(groups))
            .group_by(ArtistAlbumRow.artist_id, ArtistAlbumRow.album_group)
            .subquery()
        )
        pages = (listed.c.albums + page_size - 1) // page_size
        stmt = select(
            func.coalesce(func.sum(listed.c.albums), 0),
            func.coalesce(func.sum(pages), 0),
            func.count(),
        ).select_from(listed)
        edges, full_pages, listings = (await self._session.execute(stmt)).one()
        return CatalogShape(
            walked_artists=artists,
            album_edges=int(edges),
            listing_requests=int(full_pages) + artists * len(groups) - listings,
        )

    async def library_status(self) -> LibraryStatus:
        """One row of headline numbers, so a sweep can be sized before it is started."""
        counts = await self.table_counts()
        fresh = await self._scalar(
            select(func.count())
            .select_from(PlaylistRow)
            .where(PlaylistRow.items_snapshot_id == PlaylistRow.snapshot_id)
        )
        fetched = await self._scalar(
            select(func.count()).select_from(ArtistRow).where(ArtistRow.fetched_at.is_not(None))
        )
        return LibraryStatus(
            playlists=counts["playlists"],
            playlists_fresh=fresh,
            playlist_tracks=await self._scalar(select(func.count()).select_from(PlaylistTrackRow)),
            artists=counts["artists"],
            artists_fetched=fetched,
            albums=counts["albums"],
            tracks=counts["tracks"],
        )

    async def _scalar(self, stmt: Select[tuple[int]]) -> int:
        return (await self._session.execute(stmt)).scalar_one()

    async def table_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for model in COUNTED_TABLES:
            stmt = select(func.count()).select_from(model)
            counts[model.__tablename__] = (await self._session.execute(stmt)).scalar_one()
        return counts

    async def _load_artists(self, rows: Sequence[ArtistRow], *, source: DataSource) -> list[Artist]:
        if not rows:
            return []
        ids = [row.id for row in rows]
        externals = (
            (
                await self._session.execute(
                    select(ArtistExternalIdRow).where(
                        ArtistExternalIdRow.artist_id.in_(ids), ArtistExternalIdRow.source == source
                    )
                )
            )
            .scalars()
            .all()
        )
        by_id = {external.artist_id: external for external in externals}
        genre_rows = (
            await self._session.execute(
                select(ArtistGenreRow.artist_id, GenreRow.name)
                .join(GenreRow, GenreRow.id == ArtistGenreRow.genre_id)
                .where(ArtistGenreRow.artist_id.in_(ids))
                .order_by(GenreRow.name)
            )
        ).all()
        image_rows = (
            (
                await self._session.execute(
                    select(ArtistImageRow)
                    .where(ArtistImageRow.artist_id.in_(ids))
                    .order_by(ArtistImageRow.artist_id, ArtistImageRow.position)
                )
            )
            .scalars()
            .all()
        )
        genres: dict[int, list[str]] = {}
        images: dict[int, list[Image]] = {}
        for artist_id, name in genre_rows:
            genres.setdefault(artist_id, []).append(name)
        for image in image_rows:
            images.setdefault(image.artist_id, []).append(
                Image(url=image.url, width=image.width, height=image.height)
            )
        results: list[Artist] = []
        for row in rows:
            external = by_id.get(row.id)
            if external is None:
                continue
            source_id = SourceId(
                value=external.external_id,
                source=external.source,
                uri=external.uri,
                href=external.href,
                external_url=external.external_url,
            )
            results.append(
                mappers.to_artist(
                    row, source_id, tuple(genres.get(row.id, ())), tuple(images.get(row.id, ()))
                )
            )
        return results
