"""The lists of artists, labels, releases and tracks, a page at a time."""

from collections import defaultdict
from collections.abc import Collection
from datetime import datetime
from typing import Any

from sqlalchemy import (
    ColumnElement,
    Select,
    SQLColumnExpression,
    and_,
    any_,
    exists,
    func,
    literal,
    select,
    union_all,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from uyecat.domain.models import (
    DataSource,
)
from uyemanager.domain.browse import (
    ArtistLibrary,
    Collaborator,
    Collected,
    EntryFilter,
    EntryItem,
    EntrySort,
    LabelArtist,
    LibraryRelation,
    Named,
    Page,
    ReleaseFilter,
    ReleaseItem,
    ReleaseSort,
    Stamp,
    TrackItem,
    WalkFacts,
    coverage,
)
from uyemanager.domain.catalog import (
    CatalogKind,
    CatalogSource,
    CreditRole,
    ReleaseType,
)
from uyemanager.domain.curation import (
    CurationKind,
    Marks,
    OwnFilter,
)
from uyemanager.infra.db.browse.collected import (
    counts_for_collected,
    followed_artist_ids,
    no_longer,
    saved_artist_ids,
    saved_group_ids,
    saved_label_ids,
    walked,
)
from uyemanager.infra.db.browse.common import (
    ENTRIES,
    LINKS,
    folded,
    live,
    named,
    stamps,
    words_match,
)
from uyemanager.infra.db.browse.keyset import (
    read_page,
)
from uyemanager.infra.db.browse.relations import (
    relations,
)
from uyemanager.infra.db.browse.walks import (
    known_releases,
    links_of,
    walks_of,
)
from uyemanager.infra.db.catalog.models import (
    CatalogArtistLinkRow,
    CatalogGroupArtistRow,
    CatalogGroupRow,
    CatalogReleaseLabelRow,
    CatalogReleaseLinkRow,
    CatalogReleaseRow,
    CatalogTrackReleaseRow,
    CatalogTrackRow,
)
from uyemanager.infra.db.curation.links import (
    own_conditions,
)
from uyemanager.infra.db.curation.repository import (
    marks_of,
)
from uyemanager.infra.db.models import (
    ArtistExternalIdRow,
    TrackArtistRow,
)

_MAIN = CreditRole.main.value


# -- artists and labels ------------------------------------------------------------------------


def _release_counts(kind: CatalogKind, ids: Collection[int] | None = None) -> Select[Any]:
    """Count the release groups credited to each artist, or released on each label."""
    column: Any
    statement: Select[Any]
    if kind is CatalogKind.artist:
        credit = CatalogGroupArtistRow
        statement = select(
            credit.artist_id.label("entry_id"), func.count().label("releases")
        ).where(credit.role == _MAIN, credit.artist_id.is_not(None))
        column = credit.artist_id
    else:
        label, release = CatalogReleaseLabelRow, CatalogReleaseRow
        statement = select(
            label.label_id.label("entry_id"),
            func.count(release.group_id.distinct()).label("releases"),
        ).join(release, release.id == label.release_id)
        column = label.label_id
    if ids is not None:
        statement = statement.where(column.in_(ids))
    return statement.group_by(column)


def _among(column: SQLColumnExpression[int], ids: Select[Any]) -> ColumnElement[bool]:
    """Match the ids of a query that names few rows of a big table.

    They are gathered first and looked up, instead of walking the table in the order of the list
    until enough of them have turned up: the planner cannot tell how few they are.
    """
    found: ColumnElement[bool] = column == any_(func.array(ids.scalar_subquery()))
    return found


def _with_collected(kind: CatalogKind, wanted: Collected) -> ColumnElement[bool]:
    _, column = LINKS[kind]
    row = ENTRIES[kind]
    counted = counts_for_collected(kind)
    if wanted is Collected.none:
        return row.id.not_in(select(column).where(counted, walked(kind)))
    some = func.bool_or(walked(kind))
    every = func.bool_and(walked(kind))
    having = every if wanted is Collected.all else and_(some, ~every)
    return row.id.in_(select(column).where(counted).group_by(column).having(having))


def _in_library(kind: CatalogKind, wanted: ArtistLibrary) -> Select[Any]:
    """Select the entries of a relation to the library. A label has no follow: saved or former."""
    ids = saved_label_ids if kind is CatalogKind.label else saved_artist_ids
    if wanted is ArtistLibrary.former:
        return no_longer(ids)
    if kind is CatalogKind.artist and wanted is ArtistLibrary.followed:
        return followed_artist_ids()
    return ids()


def _entry_conditions(kind: CatalogKind, where: EntryFilter) -> list[ColumnElement[bool]]:
    row = ENTRIES[kind]
    link, column = LINKS[kind]
    conditions: list[ColumnElement[bool]] = []
    if where.query is not None:
        conditions.append(words_match(row.name, where.query))
    if where.source is not None:
        conditions.append(exists().where(column == row.id, link.source == where.source, live(link)))
    if where.library is not None:
        conditions.append(_among(row.id, _in_library(kind, where.library)))
    if where.collected is not None:
        conditions.append(_with_collected(kind, where.collected))
    conditions += own_conditions(CurationKind(kind.value), row.id, where.own)
    return conditions


async def entries(
    session: AsyncSession,
    kind: CatalogKind,
    where: EntryFilter,
    sort: EntrySort,
    *,
    cursor: str | None,
    limit: int,
) -> Page[EntryItem]:
    row = ENTRIES[kind]
    statement = select(row.id, row.name, row.added_at).where(*_entry_conditions(kind, where))
    by: list[tuple[ColumnElement[Any], type]]
    if sort is EntrySort.name:
        by = [(folded(row.name), str)]
    elif sort is EntrySort.added:
        by = [(row.added_at.expression, datetime)]
    else:
        counts = _release_counts(kind).subquery()
        statement = statement.outerjoin(counts, counts.c.entry_id == row.id)
        by = [(func.coalesce(counts.c.releases, 0), int)]
    rows, following = await read_page(
        session,
        statement,
        order=f"{kind.value}-{sort.value}",
        by=[*by, (row.id.expression, int)],
        descending=sort is not EntrySort.name,
        cursor=cursor,
        limit=limit,
    )
    ids = [found.id for found in rows]
    if not ids:
        return Page((), following)

    counts_of = dict((await session.execute(_release_counts(kind, ids))).tuples().all())
    origin = await stamps(session, kind, ids)
    _, column = LINKS[kind]
    any_walked = func.bool_or(walked(kind))
    all_walked = func.bool_and(walked(kind))
    collected = {
        entry_id: Collected.all if every else Collected.some if some else Collected.none
        for entry_id, some, every in await session.execute(
            select(column, any_walked, all_walked)
            .where(column.in_(ids), counts_for_collected(kind))
            .group_by(column)
        )
    }
    relation = await relations(session, kind, ids)
    found_links = await links_of(session, kind, ids)
    walks = await walks_of(session, kind, [link for _, link in found_links])
    known = await known_releases(session, kind, ids)
    marks = await marks_of(session, CurationKind(kind.value), ids)
    records: defaultdict[int, list[WalkFacts]] = defaultdict(list)
    for entry_id, link in found_links:
        records[entry_id].append(walks[link.key])
    return Page(
        [
            EntryItem(
                entry=Named(found.id, found.name, origin.get(found.id, Stamp())),
                added_at=found.added_at,
                releases=counts_of.get(found.id, 0),
                collected=collected.get(found.id, Collected.none),
                library=relation.get(found.id, LibraryRelation()),
                coverage=coverage(records[found.id], known.get(found.id, {})),
                marks=marks.get(found.id, Marks()),
            )
            for found in rows
        ],
        following,
    )


async def collaborators(
    session: AsyncSession, artist_id: int, cursor: str | None, limit: int
) -> Page[Collaborator]:
    """List who else is credited with an artist, on releases as a main artist, or on tracks."""
    mine, theirs = aliased(CatalogGroupArtistRow), aliased(CatalogGroupArtistRow)
    releases = (
        select(
            theirs.artist_id.label("artist_id"),
            func.count().label("releases"),
            literal(0).label("tracks"),
        )
        .join(mine, mine.group_id == theirs.group_id)
        .where(
            mine.artist_id == artist_id,
            mine.role == _MAIN,
            theirs.role == _MAIN,
            theirs.artist_id != artist_id,
        )
        .group_by(theirs.artist_id)
    )
    link, ids = CatalogArtistLinkRow, ArtistExternalIdRow
    own = (
        select(ids.artist_id)
        .join(link, link.source_key == ids.external_id)
        .where(
            ids.source == DataSource.spotify,
            link.source == CatalogSource.spotify,
            link.artist_id == artist_id,
            live(link),
        )
    )
    first, second = aliased(TrackArtistRow), aliased(TrackArtistRow)
    tracks_shared = (
        select(
            link.artist_id.label("artist_id"),
            literal(0).label("releases"),
            func.count(first.track_id.distinct()).label("tracks"),
        )
        .select_from(first)
        .join(second, second.track_id == first.track_id)
        .join(ids, and_(ids.artist_id == second.artist_id, ids.source == DataSource.spotify))
        .join(
            link,
            and_(
                link.source == CatalogSource.spotify,
                link.source_key == ids.external_id,
                live(link),
            ),
        )
        .where(first.artist_id.in_(own), link.artist_id != artist_id)
        .group_by(link.artist_id)
    )
    shared = union_all(releases, tracks_shared).subquery()
    total = (
        select(
            shared.c.artist_id,
            func.sum(shared.c.releases).label("releases"),
            func.sum(shared.c.tracks).label("tracks"),
        )
        .where(*own_conditions(CurationKind.artist, shared.c.artist_id, OwnFilter()))
        .group_by(shared.c.artist_id)
        .subquery()
    )
    rows, following = await read_page(
        session,
        select(total.c.artist_id),
        order="collaborators",
        by=[(total.c.releases, int), (total.c.tracks, int), (total.c.artist_id, int)],
        descending=True,
        cursor=cursor,
        limit=limit,
    )
    names = await named(session, CatalogKind.artist, [row.artist_id for row in rows])
    return Page(
        [Collaborator(names[row.artist_id], int(row.sort_0), int(row.sort_1)) for row in rows],
        following,
    )


async def label_artists(
    session: AsyncSession, label_id: int, cursor: str | None, limit: int
) -> Page[LabelArtist]:
    label, release, credit = CatalogReleaseLabelRow, CatalogReleaseRow, CatalogGroupArtistRow
    groups = (
        select(release.group_id)
        .join(label, label.release_id == release.id)
        .where(label.label_id == label_id)
    )
    counted = (
        select(credit.artist_id, func.count().label("releases"))
        .where(
            credit.group_id.in_(groups),
            credit.role == _MAIN,
            credit.artist_id.is_not(None),
            *own_conditions(CurationKind.artist, credit.artist_id, OwnFilter()),
        )
        .group_by(credit.artist_id)
        .subquery()
    )
    rows, following = await read_page(
        session,
        select(counted.c.artist_id),
        order="label-artists",
        by=[(counted.c.releases, int), (counted.c.artist_id, int)],
        descending=True,
        cursor=cursor,
        limit=limit,
    )
    names = await named(session, CatalogKind.artist, [row.artist_id for row in rows])
    return Page([LabelArtist(names[row.artist_id], row.sort_0) for row in rows], following)


# -- releases ----------------------------------------------------------------------------------


def _saved_conditions(where: ReleaseFilter) -> list[ColumnElement[bool]]:
    """Say which releases are saved, or were saved earlier and are not now."""
    group = CatalogGroupRow
    conditions: list[ColumnElement[bool]] = []
    if where.saved is not None:
        saved = group.id.in_(saved_group_ids())
        conditions.append(saved if where.saved else ~saved)
    if where.saved_before is not None:
        before = group.id.in_(no_longer(saved_group_ids))
        conditions.append(before if where.saved_before else ~before)
    return conditions


def _release_conditions(where: ReleaseFilter) -> list[ColumnElement[bool]]:
    group, release, link = CatalogGroupRow, CatalogReleaseRow, CatalogReleaseLinkRow
    conditions: list[ColumnElement[bool]] = []
    if where.query is not None:
        conditions.append(words_match(group.title, where.query))
    if where.type is not None:
        conditions.append(group.type == where.type)
    if where.year_from is not None:
        conditions.append(group.year >= where.year_from)
    if where.year_to is not None:
        conditions.append(group.year <= where.year_to)
    if where.source is not None:
        conditions.append(
            exists()
            .where(release.group_id == group.id)
            .where(link.release_id == release.id, link.source == where.source, live(link))
        )
    conditions += _saved_conditions(where)
    if where.artist_id is not None:
        credit = CatalogGroupArtistRow
        credited = select(credit.group_id).where(credit.artist_id == where.artist_id)
        if where.role is not None:
            credited = credited.where(credit.role == where.role.value)
        conditions.append(_among(group.id, credited))
    if where.label_id is not None:
        label = CatalogReleaseLabelRow
        labelled = (
            select(release.group_id)
            .join(label, label.release_id == release.id)
            .where(label.label_id == where.label_id)
        )
        conditions.append(_among(group.id, labelled))
    conditions += own_conditions(CurationKind.group, group.id, where.own)
    return conditions


def year_key() -> ColumnElement[int]:
    """Return what releases are ordered by year with: those without one come last."""
    return func.coalesce(CatalogGroupRow.year, 0)


async def releases(
    session: AsyncSession,
    where: ReleaseFilter,
    sort: ReleaseSort,
    cursor: str | None,
    limit: int,
) -> Page[ReleaseItem]:
    group = CatalogGroupRow
    by: tuple[ColumnElement[Any], type]
    if sort is ReleaseSort.name:
        by = (folded(group.title), str)
    elif sort is ReleaseSort.added:
        by = (group.added_at.expression, datetime)
    else:
        by = (year_key(), int)
    rows, following = await read_page(
        session,
        select(group.id).where(*_release_conditions(where)),
        order=f"release-{sort.value}",
        by=[by, (group.id.expression, int)],
        descending=sort is not ReleaseSort.name,
        cursor=cursor,
        limit=limit,
    )
    return Page(await release_items(session, [row.id for row in rows]), following)


async def release_items(session: AsyncSession, group_ids: list[int]) -> list[ReleaseItem]:
    """Describe release groups as a list shows them, in the order of the ids."""
    if not group_ids:
        return []
    group, credit, release = CatalogGroupRow, CatalogGroupArtistRow, CatalogReleaseRow
    found = {
        row.id: row
        for row in await session.execute(
            select(group.id, group.title, group.type, group.year, group.added_at).where(
                group.id.in_(group_ids)
            )
        )
    }
    credits_ = (
        await session.execute(
            select(credit.group_id, credit.artist_id, credit.name)
            .where(credit.group_id.in_(group_ids), credit.role == _MAIN)
            .order_by(credit.group_id, credit.position)
        )
    ).all()
    artists = await stamps(
        session, CatalogKind.artist, {c.artist_id for c in credits_ if c.artist_id}
    )
    editions = dict(
        (
            await session.execute(
                select(release.group_id, func.count())
                .where(release.group_id.in_(group_ids))
                .group_by(release.group_id)
            )
        )
        .tuples()
        .all()
    )
    saved = set(await session.scalars(saved_group_ids().where(release.group_id.in_(group_ids))))
    origin = await stamps(session, CatalogKind.group, group_ids)
    marks = await marks_of(session, CurationKind.group, group_ids)
    return [
        ReleaseItem(
            id=row.id,
            title=row.title,
            type=ReleaseType(row.type),
            year=row.year,
            added_at=row.added_at,
            artists=tuple(
                Named(c.artist_id, c.name, artists.get(c.artist_id, Stamp()))
                for c in credits_
                if c.group_id == row.id
            ),
            editions=editions.get(row.id, 0),
            saved=row.id in saved,
            stamp=origin.get(row.id, Stamp()),
            marks=marks.get(row.id, Marks()),
        )
        for row in (found[group_id] for group_id in group_ids)
    ]


# -- tracks ------------------------------------------------------------------------------------


def track_statement() -> Select[Any]:
    """Select what ``track_item`` reads of the tracks of the catalog."""
    track, release = CatalogTrackRow, CatalogTrackReleaseRow
    return select(
        track.id,
        track.source,
        track.title,
        track.artists,
        track.duration_ms,
        track.isrc,
        track.explicit,
        track.year,
        release.title.label("release_title"),
        release.cover_url,
        track.added_at,
    ).outerjoin(
        release,
        and_(release.source == track.release_source, release.source_key == track.release_key),
    )


def track_item(row: Any, marks: Marks | None = None) -> TrackItem:  # noqa: ANN401
    return TrackItem(
        id=row.id,
        source=CatalogSource(row.source),
        title=row.title,
        artists=tuple(row.artists),
        duration_ms=row.duration_ms,
        isrc=row.isrc,
        explicit=row.explicit,
        year=row.year,
        release_title=row.release_title,
        cover_url=row.cover_url,
        added_at=row.added_at,
        marks=marks or Marks(),
    )


async def tracks(
    session: AsyncSession, query: str | None, own: OwnFilter, cursor: str | None, limit: int
) -> Page[TrackItem]:
    track = CatalogTrackRow
    statement = track_statement().where(*own_conditions(CurationKind.track, track.id, own))
    if query is not None:
        statement = statement.where(track.search.bool_op("@@")(func.published.search_query(query)))
    rows, following = await read_page(
        session,
        statement,
        order="track-added",
        by=[(track.added_at.expression, datetime), (track.id.expression, int)],
        descending=True,
        cursor=cursor,
        limit=limit,
    )
    marks = await marks_of(session, CurationKind.track, [row.id for row in rows])
    return Page([track_item(row, marks.get(row.id)) for row in rows], following)
