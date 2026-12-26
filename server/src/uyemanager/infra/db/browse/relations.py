"""What of the Spotify library artists and labels are part of, now and at earlier scans."""

from collections.abc import Collection
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from uyecat.domain.models import (
    DataSource,
    TaskKind,
)
from uyemanager.domain.browse import (
    LibraryRelation,
)
from uyemanager.domain.catalog import (
    CatalogKind,
    CatalogSource,
)
from uyemanager.infra.db.browse.collected import (
    followed_artist_ids,
    no_longer,
)
from uyemanager.infra.db.browse.common import (
    LINKS,
    live,
    members,
)
from uyemanager.infra.db.catalog.models import (
    CatalogReleaseLabelRow,
    CatalogReleaseLinkRow,
)
from uyemanager.infra.db.models import (
    AlbumArtistRow,
    AlbumExternalIdRow,
    AlbumTrackRow,
    ArtistExternalIdRow,
    TrackArtistRow,
)


def _of_artists(ids: Collection[int], *, past: bool) -> tuple[Select[Any], Select[Any]]:
    """Count the saved albums and tracks each artist is credited on."""
    link, column = LINKS[CatalogKind.artist]
    external = ArtistExternalIdRow

    def counted(credit: Any, item: Any, kind: TaskKind, entity: str) -> Select[Any]:  # noqa: ANN401
        saved = members(kind, entity, past=past).subquery()
        return (
            select(column, func.count(item.distinct()))
            .join(external, external.external_id == link.source_key)
            .join(credit, credit.artist_id == external.artist_id)
            .where(
                external.source == DataSource.spotify,
                link.source == CatalogSource.spotify,
                column.in_(ids),
                live(link),
                item.in_(select(saved.c.entity_id)),
            )
            .group_by(column)
        )

    return (
        counted(AlbumArtistRow, AlbumArtistRow.album_id, TaskKind.saved_albums, "album"),
        counted(TrackArtistRow, TrackArtistRow.track_id, TaskKind.saved_tracks, "track"),
    )


def _of_labels(ids: Collection[int], *, past: bool) -> tuple[Select[Any], Select[Any]]:
    """Count the saved albums each label released, and the saved tracks on its releases."""
    albums = members(TaskKind.saved_albums, "album", past=past).subquery()
    tracks = members(TaskKind.saved_tracks, "track", past=past).subquery()
    label, release, external = CatalogReleaseLabelRow, CatalogReleaseLinkRow, AlbumExternalIdRow
    released = (
        select(label.label_id, external.album_id)
        .join(release, release.release_id == label.release_id)
        .join(external, external.external_id == release.source_key)
        .where(
            external.source == DataSource.spotify,
            release.source == CatalogSource.spotify,
            label.label_id.in_(ids),
            live(release),
        )
        .distinct()
        .subquery()
    )
    return (
        select(released.c.label_id, func.count())
        .join(albums, albums.c.entity_id == released.c.album_id)
        .group_by(released.c.label_id),
        select(released.c.label_id, func.count(AlbumTrackRow.track_id.distinct()))
        .join(AlbumTrackRow, AlbumTrackRow.album_id == released.c.album_id)
        .join(tracks, tracks.c.entity_id == AlbumTrackRow.track_id)
        .group_by(released.c.label_id),
    )


async def _among(session: AsyncSession, ids: Collection[int], query: Select[Any]) -> set[int]:
    chosen = query.subquery()
    found = next(iter(chosen.c))
    return set(await session.scalars(select(found).where(found.in_(ids))))


async def relations(
    session: AsyncSession, kind: CatalogKind, ids: Collection[int]
) -> dict[int, LibraryRelation]:
    """Return what the library has of each entry; one it has nothing of is left out."""
    items = _of_artists if kind is CatalogKind.artist else _of_labels
    statements = [*items(ids, past=False), *items(ids, past=True)]
    albums, tracks, albums_before, tracks_before = [
        dict((await session.execute(statement)).tuples().all()) for statement in statements
    ]
    followed: set[int] = set()
    followed_before: set[int] = set()
    if kind is CatalogKind.artist:
        followed = await _among(session, ids, followed_artist_ids())
        followed_before = await _among(session, ids, no_longer(followed_artist_ids))
    result = {}
    for entry_id in ids:
        relation = LibraryRelation(
            followed=entry_id in followed,
            saved_albums=albums.get(entry_id, 0),
            saved_tracks=tracks.get(entry_id, 0),
            followed_before=entry_id in followed_before,
            saved_albums_before=albums_before.get(entry_id, 0),
            saved_tracks_before=tracks_before.get(entry_id, 0),
        )
        if relation != LibraryRelation():
            result[entry_id] = relation
    return result
