"""The Spotify library as the scans have collected it: what is in it, and what was."""

from collections import defaultdict
from collections.abc import Collection
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, Select, Text, and_, exists, func, select, union
from sqlalchemy.ext.asyncio import AsyncSession

from uyecat.domain.models import (
    DataSource,
    TaskKind,
    TaskSource,
)
from uyemanager.domain.browse import (
    FollowedArtist,
    LibrarySummary,
    LibraryTrack,
    Page,
    Playlist,
    SavedAlbum,
)
from uyemanager.domain.catalog import (
    CatalogKind,
    CatalogSource,
    SourceKey,
)
from uyemanager.domain.source_keys import (
    source_url,
)
from uyemanager.infra.db.browse.common import (
    LINKS,
    folded,
    live,
    members,
    own_playlist_owners,
)
from uyemanager.infra.db.browse.keyset import (
    read_page,
)
from uyemanager.infra.db.catalog.models import (
    CatalogReleaseRow,
    CatalogTrackLinkRow,
)
from uyemanager.infra.db.models import (
    AlbumArtistRow,
    AlbumCompletionRow,
    AlbumExternalIdRow,
    AlbumImageRow,
    AlbumRow,
    AlbumTrackRow,
    ArtistAlbumRow,
    ArtistExternalIdRow,
    ArtistRow,
    CatalogCompletionRow,
    PlaylistExternalIdRow,
    PlaylistImageRow,
    PlaylistRow,
    PlaylistTrackRow,
    TaskRow,
    TrackArtistRow,
    TrackExternalIdRow,
    TrackRow,
)


async def summary(session: AsyncSession) -> LibrarySummary:
    followed = members(TaskKind.followed_artists, "artist").subquery()
    albums = members(TaskKind.saved_albums, "album").subquery()
    tracks = members(TaskKind.saved_tracks, "track").subquery()
    playlists = members(TaskKind.my_playlists, "playlist").subquery()
    total = func.count()

    async def count(statement: Select[Any]) -> int:
        return await session.scalar(statement) or 0

    async def former(kind: TaskKind, entity: str) -> int:
        gone = members(kind, entity, past=True).subquery()
        return await count(select(total).select_from(gone))

    return LibrarySummary(
        followed_artists=await count(select(total).select_from(followed)),
        followed_artists_walked=await count(
            select(total)
            .select_from(followed)
            .where(exists().where(CatalogCompletionRow.artist_id == followed.c.entity_id))
        ),
        saved_albums=await count(select(total).select_from(albums)),
        saved_albums_stored=await count(
            select(total)
            .select_from(albums)
            .where(exists().where(AlbumCompletionRow.album_id == albums.c.entity_id))
        ),
        saved_tracks=await count(select(total).select_from(tracks)),
        playlists=await count(select(total).select_from(playlists)),
        playlists_current=await count(
            select(total)
            .select_from(playlists)
            .join(PlaylistRow, PlaylistRow.id == playlists.c.entity_id)
            .where(PlaylistRow.items_snapshot_id == PlaylistRow.snapshot_id)
        ),
        former_followed_artists=await former(TaskKind.followed_artists, "artist"),
        former_saved_albums=await former(TaskKind.saved_albums, "album"),
        former_saved_tracks=await former(TaskKind.saved_tracks, "track"),
        former_playlists=await former(TaskKind.my_playlists, "playlist"),
    )


async def _newest(
    session: AsyncSession,
    kind: TaskKind,
    entity: str,
    ids: Any,  # noqa: ANN401
    *,
    column: ColumnElement[int],
    order: str,
    past: bool,
    cursor: str | None,
    limit: int,
) -> tuple[list[Any], str | None]:
    """Page through the items of one kind, the latest saved first.

    Each row has ``entity_id``, ``since``, ``external_id`` and ``external_url``.
    """
    saved = members(kind, entity, past=past).subquery()
    statement = (
        select(saved.c.entity_id, saved.c.since, ids.external_id, ids.external_url)
        .join(saved, saved.c.entity_id == column)
        .where(ids.source == DataSource.spotify)
    )
    return await read_page(
        session,
        statement,
        order=f"{order}-past" if past else order,
        by=[(saved.c.since, datetime), (saved.c.entity_id, int)],
        descending=True,
        cursor=cursor,
        limit=limit,
    )


def _url(kind: CatalogKind, key: str, url: str | None) -> str | None:
    return url or source_url(kind, SourceKey(CatalogSource.spotify, key))


async def followed(
    session: AsyncSession, past: bool, cursor: str | None, limit: int
) -> Page[FollowedArtist]:
    ids = ArtistExternalIdRow
    rows, following = await _newest(
        session,
        TaskKind.followed_artists,
        "artist",
        ids,
        column=ids.artist_id.expression,
        order="followed",
        past=past,
        cursor=cursor,
        limit=limit,
    )
    internal = [row.entity_id for row in rows]
    names = dict(
        (
            await session.execute(
                select(ArtistRow.id, ArtistRow.name).where(ArtistRow.id.in_(internal))
            )
        )
        .tuples()
        .all()
    )
    done = CatalogCompletionRow
    walked = dict(
        (
            await session.execute(
                select(done.artist_id, func.max(done.completed_at))
                .where(done.artist_id.in_(internal))
                .group_by(done.artist_id)
            )
        )
        .tuples()
        .all()
    )
    stored = dict(
        (
            await session.execute(
                select(ArtistAlbumRow.artist_id, func.count())
                .where(ArtistAlbumRow.artist_id.in_(internal))
                .group_by(ArtistAlbumRow.artist_id)
            )
        )
        .tuples()
        .all()
    )
    entries = await _entries(session, CatalogKind.artist, [row.external_id for row in rows])
    return Page(
        [
            FollowedArtist(
                spotify_id=row.external_id,
                name=names.get(row.entity_id, ""),
                url=_url(CatalogKind.artist, row.external_id, row.external_url),
                since=row.since,
                artist_id=entries.get(row.external_id),
                collected_at=walked.get(row.entity_id),
                releases_stored=stored.get(row.entity_id, 0),
            )
            for row in rows
        ],
        following,
    )


async def _entries(
    session: AsyncSession, kind: CatalogKind, keys: Collection[str]
) -> dict[str, int]:
    """Return the catalog ids of Spotify artists or albums."""
    link, column = LINKS[kind]
    found = await session.execute(
        select(link.source_key, column).where(
            link.source == CatalogSource.spotify, link.source_key.in_(keys), live(link)
        )
    )
    return dict(found.tuples().all())


async def albums(
    session: AsyncSession, past: bool, cursor: str | None, limit: int
) -> Page[SavedAlbum]:
    ids = AlbumExternalIdRow
    rows, following = await _newest(
        session,
        TaskKind.saved_albums,
        "album",
        ids,
        column=ids.album_id.expression,
        order="albums",
        past=past,
        cursor=cursor,
        limit=limit,
    )
    internal = [row.entity_id for row in rows]
    facts = {
        row.id: row
        for row in await session.execute(
            select(AlbumRow.id, AlbumRow.name, AlbumRow.total_tracks).where(
                AlbumRow.id.in_(internal)
            )
        )
    }
    artists = await _credits(session, AlbumArtistRow, AlbumArtistRow.album_id, internal)
    stored = dict(
        (
            await session.execute(
                select(AlbumTrackRow.album_id, func.count())
                .where(AlbumTrackRow.album_id.in_(internal))
                .group_by(AlbumTrackRow.album_id)
            )
        )
        .tuples()
        .all()
    )
    covers = await _covers(session, AlbumImageRow, AlbumImageRow.album_id, internal)
    releases = await _entries(session, CatalogKind.release, [row.external_id for row in rows])
    release = CatalogReleaseRow
    groups = dict(
        (
            await session.execute(
                select(release.id, release.group_id).where(release.id.in_(releases.values()))
            )
        )
        .tuples()
        .all()
    )
    return Page(
        [
            SavedAlbum(
                spotify_id=row.external_id,
                title=facts[row.entity_id].name,
                artists=artists.get(row.entity_id, ()),
                added_at=row.since,
                group_id=groups.get(releases.get(row.external_id, 0)),
                total_tracks=facts[row.entity_id].total_tracks,
                tracks_stored=stored.get(row.entity_id, 0),
                cover_url=covers.get(row.entity_id),
                url=_url(CatalogKind.release, row.external_id, row.external_url),
            )
            for row in rows
        ],
        following,
    )


async def _credits(
    session: AsyncSession,
    credit: Any,  # noqa: ANN401
    column: Any,  # noqa: ANN401
    ids: Collection[int],
) -> dict[int, tuple[str, ...]]:
    rows = await session.execute(
        select(column, ArtistRow.name)
        .join(ArtistRow, ArtistRow.id == credit.artist_id)
        .where(column.in_(ids))
        .order_by(column, credit.position, credit.artist_id)
    )
    found: defaultdict[int, list[str]] = defaultdict(list)
    for entity_id, name in rows:
        found[entity_id].append(name)
    return {entity_id: tuple(names) for entity_id, names in found.items()}


async def _covers(
    session: AsyncSession,
    image: Any,  # noqa: ANN401
    column: Any,  # noqa: ANN401
    ids: Collection[int],
) -> dict[int, str]:
    rows = await session.execute(
        select(column, image.url)
        .distinct(column)
        .where(column.in_(ids))
        .order_by(column, image.position, image.url)
    )
    return dict(rows.tuples().all())


async def _track_items(session: AsyncSession, internal: list[int]) -> dict[int, dict[str, Any]]:
    """Return what a list shows of Spotify tracks, by their internal ids."""
    ids, link = TrackExternalIdRow, CatalogTrackLinkRow
    rows = await session.execute(
        select(
            TrackRow.id,
            ids.external_id,
            ids.external_url,
            TrackRow.name,
            TrackRow.duration_ms,
            TrackRow.isrc,
            AlbumRow.name.label("album"),
            link.track_id,
        )
        .join(ids, and_(ids.track_id == TrackRow.id, ids.source == DataSource.spotify))
        .outerjoin(AlbumRow, AlbumRow.id == TrackRow.album_id)
        .outerjoin(
            link, and_(link.source == CatalogSource.spotify, link.source_key == ids.external_id)
        )
        .where(TrackRow.id.in_(internal))
    )
    artists = await _credits(session, TrackArtistRow, TrackArtistRow.track_id, internal)
    return {
        row.id: {
            "spotify_id": row.external_id,
            "title": row.name,
            "artists": artists.get(row.id, ()),
            "album": row.album or "",
            "duration_ms": row.duration_ms or None,
            "isrc": row.isrc,
            "url": row.external_url or f"https://open.spotify.com/track/{row.external_id}",
            "track_id": row.track_id,
        }
        for row in rows
    }


async def tracks(
    session: AsyncSession, past: bool, cursor: str | None, limit: int
) -> Page[LibraryTrack]:
    ids = TrackExternalIdRow
    rows, following = await _newest(
        session,
        TaskKind.saved_tracks,
        "track",
        ids,
        column=ids.track_id.expression,
        order="tracks",
        past=past,
        cursor=cursor,
        limit=limit,
    )
    items = await _track_items(session, [row.entity_id for row in rows])
    return Page(
        [LibraryTrack(added_at=row.since, **items[row.entity_id]) for row in rows], following
    )


async def _own_owners(session: AsyncSession) -> set[str]:
    """Return the ids the user is known by: no table holds it, but some runs name it."""
    # What a scan of one's own playlists alone linked, and whose playlists a deepen was asked for.
    deepened = select(func.cast(TaskRow.params["playlist_owner_id"].astext, Text)).where(
        TaskRow.source == TaskSource.spotify, TaskRow.params.has_key("playlist_owner_id")
    )
    owners = union(own_playlist_owners(), deepened)
    return {owner for owner in await session.scalars(owners) if owner}


def _playlist_statement() -> Select[Any]:
    ids = PlaylistExternalIdRow
    return select(
        PlaylistRow.id,
        ids.external_id,
        ids.external_url,
        PlaylistRow.name,
        PlaylistRow.owner_id,
        PlaylistRow.owner_name,
        PlaylistRow.total_tracks,
        PlaylistRow.snapshot_id,
        PlaylistRow.items_snapshot_id,
    ).join(ids, and_(ids.playlist_id == PlaylistRow.id, ids.source == DataSource.spotify))


async def _playlists(session: AsyncSession, rows: list[Any]) -> list[Playlist]:
    internal = [row.id for row in rows]
    stored = dict(
        (
            await session.execute(
                select(PlaylistTrackRow.playlist_id, func.count())
                .where(PlaylistTrackRow.playlist_id.in_(internal))
                .group_by(PlaylistTrackRow.playlist_id)
            )
        )
        .tuples()
        .all()
    )
    covers = await _covers(session, PlaylistImageRow, PlaylistImageRow.playlist_id, internal)
    owners = await _own_owners(session) if rows else set()
    return [
        Playlist(
            spotify_id=row.external_id,
            name=row.name,
            owner_name=row.owner_name,
            own=row.owner_id in owners if owners else None,
            total_tracks=row.total_tracks,
            tracks_stored=stored.get(row.id, 0),
            items_current=row.snapshot_id is not None and row.items_snapshot_id == row.snapshot_id,
            cover_url=covers.get(row.id),
            url=row.external_url or f"https://open.spotify.com/playlist/{row.external_id}",
        )
        for row in rows
    ]


async def playlists(
    session: AsyncSession, past: bool, cursor: str | None, limit: int
) -> Page[Playlist]:
    mine = members(TaskKind.my_playlists, "playlist", past=past).subquery()
    rows, following = await read_page(
        session,
        _playlist_statement().where(PlaylistRow.id.in_(select(mine.c.entity_id))),
        order="playlists-past" if past else "playlists",
        by=[(folded(PlaylistRow.name), str), (PlaylistRow.id.expression, int)],
        descending=False,
        cursor=cursor,
        limit=limit,
    )
    return Page(await _playlists(session, rows), following)


async def playlist(session: AsyncSession, spotify_id: str) -> Playlist | None:
    rows = list(
        await session.execute(
            _playlist_statement().where(PlaylistExternalIdRow.external_id == spotify_id)
        )
    )
    found = await _playlists(session, rows)
    return found[0] if found else None


async def playlist_tracks(
    session: AsyncSession, spotify_id: str, cursor: str | None, limit: int
) -> Page[LibraryTrack]:
    ids, item = PlaylistExternalIdRow, PlaylistTrackRow
    of = (
        select(ids.playlist_id)
        .where(ids.source == DataSource.spotify, ids.external_id == spotify_id)
        .scalar_subquery()
    )
    rows, following = await read_page(
        session,
        select(item.position, item.track_id, item.added_at).where(item.playlist_id == of),
        order="playlist-tracks",
        by=[(item.position.expression, int)],
        descending=False,
        cursor=cursor,
        limit=limit,
    )
    items = await _track_items(session, [row.track_id for row in rows])
    return Page(
        [
            LibraryTrack(added_at=row.added_at, position=row.position, **items[row.track_id])
            for row in rows
            if row.track_id in items
        ],
        following,
    )
