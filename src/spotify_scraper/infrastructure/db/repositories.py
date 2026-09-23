"""Idempotent persistence for catalog entities.

Parent rows are upserted with ``ON CONFLICT DO UPDATE``; child collections are replaced
wholesale so a re-scrape never leaves orphaned images, credits or markets behind.
"""

from collections.abc import AsyncIterator, Callable, Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import CompoundSelect, Select, Table, and_, case, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute
from sqlalchemy.sql.elements import ColumnElement

from spotify_scraper.domain.models import (
    Album,
    AlbumGroup,
    AlbumType,
    Artist,
    ArtistAlbumLink,
    ArtistCredit,
    CatalogShape,
    DataSource,
    DeepScope,
    EntityLink,
    EntityType,
    Image,
    LibraryStatus,
    Playlist,
    PlaylistTrack,
    RateLimit,
    RawPayload,
    ReleaseSummary,
    ScrapeTask,
    SourceId,
    TaskEntityRole,
    TaskKind,
    TaskListFilter,
    Track,
)
from spotify_scraper.infrastructure.db import mappers
from spotify_scraper.infrastructure.db.chunks import chunked
from spotify_scraper.infrastructure.db.identity import IdentityResolver
from spotify_scraper.infrastructure.db.models import (
    AlbumArtistRow,
    AlbumCopyrightRow,
    AlbumExternalIdRow,
    AlbumImageRow,
    AlbumMarketRow,
    AlbumRow,
    ArtistAlbumRow,
    ArtistExternalIdRow,
    ArtistGenreRow,
    ArtistImageRow,
    ArtistRow,
    GenreRow,
    PlaylistExternalIdRow,
    PlaylistImageRow,
    PlaylistRow,
    PlaylistTrackRow,
    RateLimitRow,
    RawPayloadRow,
    TaskEntityRow,
    TaskRow,
    TrackArtistRow,
    TrackMarketRow,
    TrackRow,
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


class SqlAlchemyCatalogRepository:
    def __init__(
        self,
        session: AsyncSession,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        identity: IdentityResolver | None = None,
    ) -> None:
        self._session = session
        self._clock = clock
        self._identity = identity or IdentityResolver(session)

    # --- writes -------------------------------------------------------------

    async def upsert_artists(self, artists: Sequence[Artist]) -> None:
        if not artists:
            return
        now = self._clock()
        keys = await self._identity.resolve(EntityType.artist, [a.source_id for a in artists])
        await self._identity.update_links(EntityType.artist, [a.source_id for a in artists])
        await self._upsert(
            ArtistRow,
            [mappers.artist_row(a, keys[a.source_id.value], now) for a in artists],
        )
        artist_ids = [keys[a.source_id.value] for a in artists]
        await self._replace_artist_genres(artists, keys)
        await self._replace_children(
            ArtistImageRow,
            ArtistImageRow.artist_id,
            artist_ids,
            [
                row
                for a in artists
                for row in mappers.image_rows("artist_id", keys[a.source_id.value], a.images)
            ],
        )

    async def upsert_artist_credits(self, artist_credits: Sequence[ArtistCredit]) -> None:
        """Insert collaborator placeholders without downgrading fully scraped artists."""
        if not artist_credits:
            return
        keys = await self._identity.resolve(
            EntityType.artist, [c.source_id for c in artist_credits]
        )
        rows = _dedupe(
            [mappers.artist_credit_row(c.name, keys[c.source_id.value]) for c in artist_credits],
            "id",
        )
        for chunk in chunked(rows):
            statement = pg_insert(ArtistRow).values(chunk)
            await self._session.execute(
                statement.on_conflict_do_update(
                    index_elements=["id"],
                    set_={"name": statement.excluded.name},
                    where=ArtistRow.is_stub.is_(True),
                )
            )

    async def upsert_albums(self, albums: Sequence[Album]) -> None:
        if not albums:
            return
        now = self._clock()
        keys = await self._identity.resolve(EntityType.album, [a.source_id for a in albums])
        await self._identity.update_links(EntityType.album, [a.source_id for a in albums])
        credit_keys = await self._identity.resolve(
            EntityType.artist, [c.source_id for a in albums for c in a.artists]
        )
        await self._upsert(
            AlbumRow, [mappers.album_row(a, keys[a.source_id.value], now) for a in albums]
        )
        album_ids = [keys[a.source_id.value] for a in albums]
        await self._replace_children(
            AlbumImageRow,
            AlbumImageRow.album_id,
            album_ids,
            [
                row
                for a in albums
                for row in mappers.image_rows("album_id", keys[a.source_id.value], a.images)
            ],
        )
        await self._replace_children(
            AlbumCopyrightRow,
            AlbumCopyrightRow.album_id,
            album_ids,
            [
                {
                    "album_id": keys[a.source_id.value],
                    "position": i,
                    "type": c.type,
                    "text": c.text,
                }
                for a in albums
                for i, c in enumerate(a.copyrights)
            ],
        )
        await self._replace_children(
            AlbumArtistRow,
            AlbumArtistRow.album_id,
            album_ids,
            _dedupe(
                [
                    {
                        "album_id": keys[a.source_id.value],
                        "artist_id": credit_keys[credit.source_id.value],
                        "position": i,
                    }
                    for a in albums
                    for i, credit in enumerate(a.artists)
                ],
                "album_id",
                "artist_id",
            ),
        )
        await self._replace_children(
            AlbumMarketRow,
            AlbumMarketRow.album_id,
            album_ids,
            [
                {"album_id": keys[a.source_id.value], "market": m}
                for a in albums
                for m in a.available_markets
            ],
        )

    async def upsert_album_stubs(self, albums: Sequence[Album]) -> None:
        """Fill in an album from the simplified copy embedded in a track.

        Writes only what a simplified payload carries, so an album already fetched in full
        keeps its label, popularity, copyrights and external ids.
        """
        if not albums:
            return
        now = self._clock()
        keys = await self._identity.resolve(EntityType.album, [a.source_id for a in albums])
        await self._identity.update_links(EntityType.album, [a.source_id for a in albums])
        credit_keys = await self._identity.resolve(
            EntityType.artist, [c.source_id for a in albums for c in a.artists]
        )
        await self._upsert(
            AlbumRow,
            [mappers.album_stub_row(a, keys[a.source_id.value], now) for a in albums],
        )
        album_ids = [keys[a.source_id.value] for a in albums]
        await self._replace_children(
            AlbumImageRow,
            AlbumImageRow.album_id,
            album_ids,
            [
                row
                for a in albums
                for row in mappers.image_rows("album_id", keys[a.source_id.value], a.images)
            ],
        )
        await self._replace_children(
            AlbumArtistRow,
            AlbumArtistRow.album_id,
            album_ids,
            _dedupe(
                [
                    {
                        "album_id": keys[a.source_id.value],
                        "artist_id": credit_keys[credit.source_id.value],
                        "position": i,
                    }
                    for a in albums
                    for i, credit in enumerate(a.artists)
                ],
                "album_id",
                "artist_id",
            ),
        )

    async def upsert_artist_album_links(self, links: Sequence[ArtistAlbumLink]) -> None:
        if not links:
            return
        artists = await self._identity.resolve(
            EntityType.artist, [link.artist_source_id for link in links]
        )
        albums = await self._identity.resolve(
            EntityType.album, [link.album_source_id for link in links]
        )
        rows = _dedupe(
            [
                {
                    "artist_id": artists[link.artist_source_id.value],
                    "album_id": albums[link.album_source_id.value],
                    "album_group": link.album_group,
                }
                for link in links
            ],
            "artist_id",
            "album_id",
        )
        await self._upsert(ArtistAlbumRow, rows)

    async def upsert_tracks(self, tracks: Sequence[Track]) -> None:
        if not tracks:
            return
        now = self._clock()
        keys = await self._identity.resolve(EntityType.track, [t.source_id for t in tracks])
        await self._identity.update_links(EntityType.track, [t.source_id for t in tracks])
        albums = await self._identity.resolve(EntityType.album, [t.album_source_id for t in tracks])
        credit_keys = await self._identity.resolve(
            EntityType.artist, [c.source_id for t in tracks for c in t.artists]
        )
        await self._upsert(
            TrackRow,
            [
                mappers.track_row(t, keys[t.source_id.value], albums[t.album_source_id.value], now)
                for t in tracks
            ],
        )
        track_ids = [keys[t.source_id.value] for t in tracks]
        await self._replace_children(
            TrackArtistRow,
            TrackArtistRow.track_id,
            track_ids,
            _dedupe(
                [
                    {
                        "track_id": keys[t.source_id.value],
                        "artist_id": credit_keys[credit.source_id.value],
                        "position": i,
                    }
                    for t in tracks
                    for i, credit in enumerate(t.artists)
                ],
                "track_id",
                "artist_id",
            ),
        )
        await self._replace_children(
            TrackMarketRow,
            TrackMarketRow.track_id,
            track_ids,
            [
                {"track_id": keys[t.source_id.value], "market": m}
                for t in tracks
                for m in t.available_markets
            ],
        )

    async def upsert_playlists(self, playlists: Sequence[Playlist]) -> None:
        if not playlists:
            return
        now = self._clock()
        keys = await self._identity.resolve(EntityType.playlist, [p.source_id for p in playlists])
        await self._identity.update_links(EntityType.playlist, [p.source_id for p in playlists])
        await self._upsert(
            PlaylistRow,
            [mappers.playlist_row(p, keys[p.source_id.value], now) for p in playlists],
        )
        await self._replace_children(
            PlaylistImageRow,
            PlaylistImageRow.playlist_id,
            [keys[p.source_id.value] for p in playlists],
            [
                row
                for p in playlists
                for row in mappers.image_rows("playlist_id", keys[p.source_id.value], p.images)
            ],
        )

    async def replace_playlist_tracks(
        self,
        playlist: SourceId,
        entries: Sequence[PlaylistTrack],
    ) -> None:
        """Replace the playlist's contents wholesale; they are a child collection, not a merge."""
        playlist_id = await self._identity.resolve_one(EntityType.playlist, playlist)
        tracks = await self._identity.resolve(
            EntityType.track, [entry.track.source_id for entry in entries]
        )
        await self._replace_children(
            PlaylistTrackRow,
            PlaylistTrackRow.playlist_id,
            [playlist_id],
            _dedupe(
                [
                    {
                        "playlist_id": playlist_id,
                        "position": entry.position,
                        "track_id": tracks[entry.track.source_id.value],
                        "added_at": entry.added_at,
                        "added_by_id": entry.added_by_id,
                        "is_local": entry.is_local,
                    }
                    for entry in entries
                ],
                "playlist_id",
                "position",
            ),
        )

    async def mark_playlist_items_fetched(
        self,
        playlist: SourceId,
        snapshot_id: str | None,
        fetched_at: datetime,
    ) -> None:
        """Record that this playlist's items are stored, for the snapshot they came from.

        Called in the same transaction as ``replace_playlist_tracks``, so the marker can
        never outlive the items it vouches for.
        """
        playlist_id = await self._identity.resolve_one(EntityType.playlist, playlist)
        await self._session.execute(
            update(PlaylistRow)
            .where(PlaylistRow.id == playlist_id)
            .values(items_snapshot_id=snapshot_id, items_fetched_at=fetched_at)
        )

    async def playlist_item_snapshots(self) -> dict[str, str]:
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
        rows = (await self._session.execute(stmt)).all()
        return {row.external_id: row.items_snapshot_id for row in rows}

    async def upsert_raw_payloads(self, payloads: Sequence[RawPayload]) -> None:
        if not payloads:
            return
        keys = await self._resolve_by_type([(p.entity_type, p.entity_source_id) for p in payloads])
        rows = _dedupe(
            [
                mappers.raw_payload_row(p, keys[(p.entity_type, p.entity_source_id.value)])
                for p in payloads
            ],
            "entity_type",
            "entity_id",
            "endpoint",
        )
        await self._upsert(RawPayloadRow, rows)

    async def link_entities(
        self,
        task_id: UUID,
        entity_type: EntityType,
        links: Sequence[EntityLink],
    ) -> None:
        """Record that *task_id* saw these entities, keeping every earlier task's rows.

        Append-only on purpose: a conflict within the same task refreshes ``last_seen_at``,
        ``role`` and ``added_at``, leaves ``first_seen_at`` alone, and never deletes. Rows
        belonging to other tasks are untouched, so provenance accumulates.
        """
        if not links:
            return
        now = self._clock()
        keys = await self._identity.resolve(entity_type, [link.source_id for link in links])
        rows = _dedupe(
            [
                {
                    "task_id": task_id,
                    "entity_type": entity_type,
                    "entity_id": keys[link.source_id.value],
                    "role": link.role,
                    "added_at": link.added_at,
                    "first_seen_at": now,
                    "last_seen_at": now,
                }
                for link in links
            ],
            "task_id",
            "entity_type",
            "entity_id",
        )
        for chunk in chunked(rows):
            statement = pg_insert(TaskEntityRow).values(chunk)
            await self._session.execute(
                statement.on_conflict_do_update(
                    index_elements=["task_id", "entity_type", "entity_id"],
                    set_={
                        "last_seen_at": statement.excluded.last_seen_at,
                        # Roles only ever get more specific, so ordering cannot demote one.
                        "role": case(
                            (
                                statement.excluded.role == TaskEntityRole.discovered,
                                TaskEntityRow.role,
                            ),
                            else_=statement.excluded.role,
                        ),
                        "added_at": func.coalesce(
                            statement.excluded.added_at, TaskEntityRow.added_at
                        ),
                    },
                )
            )

    async def iter_raw_payloads(
        self,
        *,
        endpoint: str | None = None,
        batch_size: int = 500,
    ) -> AsyncIterator[list[RawPayload]]:
        """Stream stored payloads in stable batches, for re-deriving entities offline."""
        stmt = select(RawPayloadRow).order_by(
            RawPayloadRow.entity_type, RawPayloadRow.entity_id, RawPayloadRow.endpoint
        )
        if endpoint is not None:
            stmt = stmt.where(RawPayloadRow.endpoint.like(endpoint))
        result = await self._session.stream_scalars(stmt.execution_options(yield_per=batch_size))
        async for rows in result.partitions(batch_size):
            yield [
                RawPayload(
                    entity_type=row.entity_type,
                    entity_source_id=SourceId(value=""),
                    endpoint=row.endpoint,
                    payload=row.payload,
                    fetched_at=row.fetched_at,
                )
                for row in rows
            ]

    async def save_task(self, task: ScrapeTask) -> None:
        await self._upsert(TaskRow, [mappers.task_row(task)])

    # --- reads --------------------------------------------------------------

    async def recent_tasks(self, limit: int) -> list[ScrapeTask]:
        stmt = select(TaskRow).order_by(TaskRow.started_at.desc()).limit(limit)
        rows = (await self._session.execute(stmt)).scalars().all()
        return [mappers.to_task(row) for row in rows]

    async def list_tasks(
        self, filters: TaskListFilter, *, limit: int, offset: int
    ) -> tuple[list[ScrapeTask], int]:
        predicates: list[ColumnElement[bool]] = []
        if filters.statuses:
            predicates.append(TaskRow.status.in_(filters.statuses))
        if filters.kinds:
            predicates.append(TaskRow.kind.in_(filters.kinds))
        if filters.target:
            predicates.append(TaskRow.target.ilike(f"%{filters.target}%"))
        if filters.since:
            predicates.append(TaskRow.started_at >= filters.since)
        if filters.until:
            predicates.append(TaskRow.started_at <= filters.until)
        stmt = select(TaskRow).where(*predicates).order_by(TaskRow.started_at.desc())
        count_stmt = select(func.count()).select_from(TaskRow).where(*predicates)
        rows = (await self._session.execute(stmt.limit(limit).offset(offset))).scalars().all()
        total = (await self._session.execute(count_stmt)).scalar_one()
        return [mappers.to_task(row) for row in rows], total

    async def child_tasks(self, task_id: UUID) -> list[ScrapeTask]:
        stmt = select(TaskRow).where(TaskRow.parent_id == task_id).order_by(TaskRow.started_at)
        rows = (await self._session.execute(stmt)).scalars().all()
        return [mappers.to_task(row) for row in rows]

    async def get_task(self, task_id: UUID) -> ScrapeTask | None:
        row = await self._session.get(TaskRow, task_id)
        return mappers.to_task(row) if row is not None else None

    async def task_entity_counts(self, task_id: UUID) -> dict[str, int]:
        stmt = (
            select(TaskEntityRow.entity_type, func.count())
            .where(TaskEntityRow.task_id == task_id)
            .group_by(TaskEntityRow.entity_type)
        )
        rows = (await self._session.execute(stmt)).all()
        return {entity_type.value: total for entity_type, total in rows}

    async def tasks_for_entity(
        self,
        entity_type: EntityType,
        source_id: SourceId,
    ) -> list[ScrapeTask]:
        keys = await self._identity.resolve(entity_type, [source_id], create=False)
        internal_id = keys.get(source_id.value)
        if internal_id is None:
            return []
        stmt = (
            select(TaskRow)
            .join(TaskEntityRow, TaskEntityRow.task_id == TaskRow.id)
            .where(TaskEntityRow.entity_type == entity_type)
            .where(TaskEntityRow.entity_id == internal_id)
            .order_by(TaskRow.started_at.desc())
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [mappers.to_task(row) for row in rows]

    async def get_artist(self, source_id: SourceId) -> Artist | None:
        keys = await self._identity.resolve(EntityType.artist, [source_id], create=False)
        internal_id = keys.get(source_id.value)
        if internal_id is None:
            return None
        row = await self._session.get(ArtistRow, internal_id)
        if row is None:
            return None
        return await self._load_artist(row)

    async def find_artists_by_name(self, name: str, limit: int) -> list[Artist]:
        stmt = (
            select(ArtistRow)
            .where(ArtistRow.name.ilike(f"%{name}%"))
            .order_by(ArtistRow.is_stub, ArtistRow.name)
            .limit(limit)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [await self._load_artist(row) for row in rows]

    async def artist_album_links(self, artist_id: int) -> list[ArtistAlbumLink]:
        stmt = (
            select(ArtistAlbumRow, ArtistExternalIdRow.external_id, AlbumExternalIdRow.external_id)
            .join(ArtistExternalIdRow, ArtistExternalIdRow.artist_id == ArtistAlbumRow.artist_id)
            .join(AlbumExternalIdRow, AlbumExternalIdRow.album_id == ArtistAlbumRow.album_id)
            .where(ArtistAlbumRow.artist_id == artist_id)
        )
        return [
            ArtistAlbumLink(
                artist_source_id=SourceId(value=artist_external, source=DataSource.spotify),
                album_source_id=SourceId(value=album_external, source=DataSource.spotify),
                album_group=AlbumGroup(row.album_group),
            )
            for row, artist_external, album_external in (await self._session.execute(stmt)).all()
        ]

    async def artist_releases(self, artist_id: int) -> list[ReleaseSummary]:
        """One row per stored release, with how many of its tracks are already persisted."""
        track_count = (
            select(TrackRow.album_id, func.count().label("stored"))
            .group_by(TrackRow.album_id)
            .subquery()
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
                func.coalesce(track_count.c.stored, 0),
            )
            .join(ArtistAlbumRow, ArtistAlbumRow.album_id == AlbumRow.id)
            .join(AlbumExternalIdRow, AlbumExternalIdRow.album_id == AlbumRow.id)
            .outerjoin(track_count, track_count.c.album_id == AlbumRow.id)
            .where(ArtistAlbumRow.artist_id == artist_id)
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
            )
            for row in (await self._session.execute(stmt)).all()
        ]

    async def artists_to_deepen(
        self,
        *,
        sources: Sequence[TaskKind],
        scope: DeepScope,
        stale_before: datetime,
    ) -> list[SourceId]:
        """Artists a full catalogue scrape still owes, chosen from what tasks already saw.

        The selection is a query over provenance rather than a list carried from the sweep
        that found them, which is what lets deepening run as its own command, days later
        and in slices.
        """
        if not sources:
            return []
        seen = self._artists_seen_by(sources, scope)
        stmt = (
            select(ArtistExternalIdRow.external_id)
            .join(ArtistRow, ArtistRow.id == ArtistExternalIdRow.artist_id)
            .where(
                ArtistExternalIdRow.source == DataSource.spotify,
                ArtistRow.id.in_(seen),
                # A stub has never been fetched at all, so it is always owed.
                or_(ArtistRow.fetched_at.is_(None), ArtistRow.fetched_at < stale_before),
            )
            .order_by(ArtistRow.id)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [SourceId(value=external_id) for external_id in rows]

    def _artists_seen_by(
        self, sources: Sequence[TaskKind], scope: DeepScope
    ) -> CompoundSelect[tuple[int]]:
        """Artist ids a task of these kinds saw, narrowed to the credits *scope* asks for."""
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
            .where(TaskRow.kind.in_(sources))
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
            .where(TaskRow.kind.in_(sources))
        )
        # An artist the task enumerated is the collection itself, not a credit on one, so
        # it belongs in either scope: `library deepen --from followed` means the artists
        # followed, whichever credits they happen to hold.
        enumerated = (
            select(TaskEntityRow.entity_id)
            .join(TaskRow, TaskRow.id == TaskEntityRow.task_id)
            .where(
                TaskEntityRow.entity_type == EntityType.artist,
                TaskRow.kind.in_(sources),
                TaskEntityRow.role.in_((TaskEntityRole.target, TaskEntityRole.member)),
            )
        )
        if scope is DeepScope.primary:
            album_credits = album_credits.where(AlbumArtistRow.position == 0)
            track_credits = track_credits.where(TrackArtistRow.position == 0)
        return album_credits.union(track_credits, enumerated)

    async def record_rate_limit(self, limit: RateLimit) -> None:
        """Keep the newest refusal per group; an older one says nothing once it is stale."""
        await self._upsert(
            RateLimitRow,
            [
                {
                    "endpoint_group": limit.endpoint_group,
                    "endpoint": limit.endpoint,
                    "resets_at": limit.resets_at,
                    "observed_at": limit.observed_at,
                }
            ],
        )

    async def rate_limits(self) -> list[RateLimit]:
        stmt = select(RateLimitRow).order_by(RateLimitRow.endpoint_group)
        rows = (await self._session.execute(stmt)).scalars().all()
        return [
            RateLimit(
                endpoint_group=row.endpoint_group,
                endpoint=row.endpoint,
                resets_at=row.resets_at,
                observed_at=row.observed_at,
            )
            for row in rows
        ]

    async def catalog_shape(self) -> CatalogShape:
        """Average an artist's release count from the walks already done."""
        stmt = select(
            func.count(func.distinct(ArtistAlbumRow.artist_id)),
            func.count(),
        ).select_from(ArtistAlbumRow)
        artists, edges = (await self._session.execute(stmt)).one()
        return CatalogShape(walked_artists=artists, album_edges=edges)

    async def library_status(self, stale_before: datetime) -> LibraryStatus:
        """One row of headline numbers, so a sweep can be sized before it is started."""
        counts = await self.table_counts()
        fresh = await self._scalar(
            select(func.count())
            .select_from(PlaylistRow)
            .where(PlaylistRow.items_snapshot_id.is_not(None))
        )
        fetched = await self._scalar(
            select(func.count()).select_from(ArtistRow).where(ArtistRow.fetched_at.is_not(None))
        )
        # The same selection `deepen` makes, so the two numbers cannot disagree: an artist
        # no task ever credited has nothing to walk from and is not owed.
        owed = len(
            await self.artists_to_deepen(
                sources=list(TaskKind), scope=DeepScope.all, stale_before=stale_before
            )
        )
        return LibraryStatus(
            playlists=counts["playlists"],
            playlists_fresh=fresh,
            playlist_tracks=await self._scalar(select(func.count()).select_from(PlaylistTrackRow)),
            artists=counts["artists"],
            artists_fetched=fetched,
            albums=counts["albums"],
            tracks=counts["tracks"],
            deepen_remaining=owed,
        )

    async def _scalar(self, stmt: Select[tuple[int]]) -> int:
        return (await self._session.execute(stmt)).scalar_one()

    async def table_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for model in COUNTED_TABLES:
            stmt = select(func.count()).select_from(model)
            counts[model.__tablename__] = (await self._session.execute(stmt)).scalar_one()
        return counts

    # --- internals ----------------------------------------------------------

    async def _resolve_by_type(
        self, pairs: Sequence[tuple[EntityType, SourceId]]
    ) -> dict[tuple[EntityType, str], int]:
        """Resolve a mixed bag of entity types in one batch per type."""
        by_type: dict[EntityType, list[SourceId]] = {}
        for entity_type, source_id in pairs:
            by_type.setdefault(entity_type, []).append(source_id)
        resolved: dict[tuple[EntityType, str], int] = {}
        for entity_type, source_ids in by_type.items():
            for value, internal_id in (
                await self._identity.resolve(entity_type, source_ids)
            ).items():
                resolved[(entity_type, value)] = internal_id
        return resolved

    async def _load_artist(self, row: ArtistRow) -> Artist:
        stmt = select(ArtistExternalIdRow).where(ArtistExternalIdRow.artist_id == row.id)
        external = (await self._session.execute(stmt)).scalars().first()
        source_id = (
            SourceId(
                value=external.external_id,
                source=external.source,
                uri=external.uri,
                href=external.href,
                external_url=external.external_url,
            )
            if external
            else SourceId(value=str(row.id))
        )
        return mappers.to_artist(
            row, source_id, await self._genres_of(row.id), await self._images_of(row.id)
        )

    async def _genres_of(self, artist_id: int) -> tuple[str, ...]:
        stmt = (
            select(GenreRow.name)
            .join(ArtistGenreRow, ArtistGenreRow.genre_id == GenreRow.id)
            .where(ArtistGenreRow.artist_id == artist_id)
            .order_by(GenreRow.name)
        )
        return tuple((await self._session.execute(stmt)).scalars().all())

    async def _images_of(self, artist_id: int) -> tuple[Image, ...]:
        stmt = (
            select(ArtistImageRow)
            .where(ArtistImageRow.artist_id == artist_id)
            .order_by(ArtistImageRow.position)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return tuple(Image(url=r.url, width=r.width, height=r.height) for r in rows)

    async def _replace_artist_genres(self, artists: Sequence[Artist], keys: dict[str, int]) -> None:
        names = sorted({genre for artist in artists for genre in artist.genres})
        genre_ids = await self._ensure_genres(names)
        await self._replace_children(
            ArtistGenreRow,
            ArtistGenreRow.artist_id,
            [keys[a.source_id.value] for a in artists],
            _dedupe(
                [
                    {"artist_id": keys[a.source_id.value], "genre_id": genre_ids[g]}
                    for a in artists
                    for g in a.genres
                    if g in genre_ids
                ],
                "artist_id",
                "genre_id",
            ),
        )

    async def _ensure_genres(self, names: Sequence[str]) -> dict[str, int]:
        if not names:
            return {}
        await self._insert_ignoring_conflicts(GenreRow, [{"name": n} for n in names])
        stmt = select(GenreRow.name, GenreRow.id).where(GenreRow.name.in_(names))
        rows = (await self._session.execute(stmt)).all()
        return {row.name: row.id for row in rows}

    async def _replace_children(
        self,
        model: type[Any],
        owner_column: InstrumentedAttribute[int],
        owner_ids: Sequence[int],
        rows: Sequence[dict[str, Any]],
    ) -> None:
        if owner_ids:
            await self._session.execute(delete(model).where(owner_column.in_(owner_ids)))
        await self._insert_ignoring_conflicts(model, rows)

    async def _insert_ignoring_conflicts(
        self, model: type[Any], rows: Sequence[dict[str, Any]]
    ) -> None:
        for chunk in chunked(rows):
            await self._session.execute(pg_insert(model).values(chunk).on_conflict_do_nothing())

    async def _upsert(self, model: type[Any], rows: Sequence[dict[str, Any]]) -> None:
        if not rows:
            return
        table: Table = model.__table__
        keys = [key for key in rows[0] if key in table.c]
        pk_names = {column.name for column in table.primary_key.columns}
        rows = _dedupe(rows, *sorted(pk_names))
        for chunk in chunked(rows):
            stmt = pg_insert(model).values(chunk)
            updates: dict[str, Any] = {k: stmt.excluded[k] for k in keys if k not in pk_names}
            if "updated_at" in table.c:
                updates["updated_at"] = func.now()
            if not updates:
                await self._session.execute(stmt.on_conflict_do_nothing())
                continue
            await self._session.execute(
                stmt.on_conflict_do_update(index_elements=sorted(pk_names), set_=updates)
            )


def _dedupe(rows: Sequence[dict[str, Any]], *key_fields: str) -> list[dict[str, Any]]:
    """Keep the last row per key so a single statement never conflicts with itself."""
    unique: dict[tuple[Any, ...], dict[str, Any]] = {}
    for row in rows:
        unique[tuple(row[field] for field in key_fields)] = row
    return list(unique.values())
