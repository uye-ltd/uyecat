"""Idempotent persistence for catalog entities.

Parent rows are upserted with ``ON CONFLICT DO UPDATE``; child collections are replaced
wholesale so a re-scrape never leaves orphaned images, credits or markets behind.
"""

from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from uyecat.domain.models import (
    Album,
    AlbumProfile,
    Artist,
    ArtistAlbumLink,
    ArtistCredit,
    CatalogProfile,
    DataSource,
    EntityType,
    Playlist,
    PlaylistTrack,
    SourceId,
    Track,
)
from uyecat.infra.db import mappers
from uyecat.infra.db.chunks import chunked
from uyecat.infra.db.models import (
    AlbumArtistRow,
    AlbumCompletionRow,
    AlbumCopyrightRow,
    AlbumImageRow,
    AlbumMarketRow,
    AlbumRow,
    ArtistAlbumRow,
    ArtistGenreRow,
    ArtistImageRow,
    ArtistRow,
    CatalogCompletionRow,
    GenreRow,
    PlaylistImageRow,
    PlaylistRow,
    PlaylistTrackRow,
    TrackArtistRow,
    TrackMarketRow,
    TrackRow,
)
from uyecat.infra.db.repository_base import SqlRepositoryBase, _dedupe


class SqlAlchemyCatalogRepository(SqlRepositoryBase):
    # --- writes -------------------------------------------------------------

    async def upsert_artists(self, artists: Sequence[Artist]) -> None:
        if not artists:
            return
        now = self._clock()
        keys = await self._identity.resolve(EntityType.artist, [a.source_id for a in artists])
        await self._identity.update_links(EntityType.artist, [a.source_id for a in artists])
        await self._upsert(
            ArtistRow,
            [mappers.artist_row(a, keys[a.source_id.key], now) for a in artists],
        )
        artist_ids = [keys[a.source_id.key] for a in artists]
        await self._replace_artist_genres(artists, keys)
        await self._replace_children(
            ArtistImageRow,
            ArtistImageRow.artist_id,
            artist_ids,
            [
                row
                for a in artists
                for row in mappers.image_rows("artist_id", keys[a.source_id.key], a.images)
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
            [mappers.artist_credit_row(c.name, keys[c.source_id.key]) for c in artist_credits],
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
            AlbumRow, [mappers.album_row(a, keys[a.source_id.key], now) for a in albums]
        )
        album_ids = [keys[a.source_id.key] for a in albums]
        await self._replace_children(
            AlbumImageRow,
            AlbumImageRow.album_id,
            album_ids,
            [
                row
                for a in albums
                for row in mappers.image_rows("album_id", keys[a.source_id.key], a.images)
            ],
        )
        await self._replace_children(
            AlbumCopyrightRow,
            AlbumCopyrightRow.album_id,
            album_ids,
            [
                {
                    "album_id": keys[a.source_id.key],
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
                        "album_id": keys[a.source_id.key],
                        "artist_id": credit_keys[credit.source_id.key],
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
                {"album_id": keys[a.source_id.key], "market": m}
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
            [mappers.album_stub_row(a, keys[a.source_id.key], now) for a in albums],
        )
        album_ids = [keys[a.source_id.key] for a in albums]
        await self._replace_children(
            AlbumImageRow,
            AlbumImageRow.album_id,
            album_ids,
            [
                row
                for a in albums
                for row in mappers.image_rows("album_id", keys[a.source_id.key], a.images)
            ],
        )
        await self._replace_children(
            AlbumArtistRow,
            AlbumArtistRow.album_id,
            album_ids,
            _dedupe(
                [
                    {
                        "album_id": keys[a.source_id.key],
                        "artist_id": credit_keys[credit.source_id.key],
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
                    "artist_id": artists[link.artist_source_id.key],
                    "album_id": albums[link.album_source_id.key],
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
                mappers.track_row(t, keys[t.source_id.key], albums[t.album_source_id.key], now)
                for t in tracks
            ],
        )
        await self._replace_children(
            TrackArtistRow,
            TrackArtistRow.track_id,
            [
                keys[t.source_id.key]
                for t in tracks
                if t.present_fields is None or "artists" in t.present_fields
            ],
            _dedupe(
                [
                    {
                        "track_id": keys[t.source_id.key],
                        "artist_id": credit_keys[credit.source_id.key],
                        "position": i,
                    }
                    for t in tracks
                    if t.present_fields is None or "artists" in t.present_fields
                    for i, credit in enumerate(t.artists)
                ],
                "track_id",
                "artist_id",
            ),
        )
        await self._replace_children(
            TrackMarketRow,
            TrackMarketRow.track_id,
            [
                keys[t.source_id.key]
                for t in tracks
                if t.present_fields is None or "available_markets" in t.present_fields
            ],
            [
                {"track_id": keys[t.source_id.key], "market": m}
                for t in tracks
                if t.present_fields is None or "available_markets" in t.present_fields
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
            [mappers.playlist_row(p, keys[p.source_id.key], now) for p in playlists],
        )
        await self._replace_children(
            PlaylistImageRow,
            PlaylistImageRow.playlist_id,
            [keys[p.source_id.key] for p in playlists],
            [
                row
                for p in playlists
                for row in mappers.image_rows("playlist_id", keys[p.source_id.key], p.images)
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
                        "track_id": tracks[entry.track.source_id.key],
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

    # --- reads --------------------------------------------------------------

    async def mark_catalog_completed(
        self, artist: SourceId, profile: CatalogProfile, completed_at: datetime
    ) -> None:
        internal = await self._identity.resolve_one(EntityType.artist, artist)
        await self._upsert(
            CatalogCompletionRow,
            [
                {
                    "artist_id": internal,
                    "source": artist.source,
                    "profile": profile.key,
                    "completed_at": completed_at,
                }
            ],
        )

    async def mark_albums_completed(
        self, albums: Sequence[SourceId], profile: AlbumProfile, completed_at: datetime
    ) -> None:
        keys = await self._identity.resolve(EntityType.album, albums)
        await self._upsert(
            AlbumCompletionRow,
            [
                {
                    "album_id": keys[album.key],
                    "profile": profile.key,
                    "completed_at": completed_at,
                }
                for album in albums
            ],
        )

    # --- internals ----------------------------------------------------------

    async def _replace_artist_genres(
        self, artists: Sequence[Artist], keys: dict[tuple[DataSource, str], int]
    ) -> None:
        names = sorted({genre for artist in artists for genre in artist.genres})
        genre_ids = await self._ensure_genres(names)
        await self._replace_children(
            ArtistGenreRow,
            ArtistGenreRow.artist_id,
            [keys[a.source_id.key] for a in artists],
            _dedupe(
                [
                    {"artist_id": keys[a.source_id.key], "genre_id": genre_ids[g]}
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
