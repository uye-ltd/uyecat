"""What several of the readers ask: names, their origin, and what a search matches."""

from collections import defaultdict
from collections.abc import Collection
from datetime import datetime
from typing import Any

from sqlalchemy import (
    ColumnElement,
    SQLColumnExpression,
    Text,
    cast,
    func,
    literal_column,
    select,
)
from sqlalchemy.ext.asyncio import AsyncSession

from uyecat.domain.models import (
    TaskKind,
    TaskSource,
)
from uyemanager.domain.browse import (
    Named,
    Stamp,
)
from uyemanager.domain.catalog import (
    CatalogKind,
    CatalogSource,
    LinkStatus,
)
from uyemanager.infra.db.catalog.models import (
    CatalogArtistLinkRow,
    CatalogArtistRow,
    CatalogLabelLinkRow,
    CatalogLabelRow,
    CatalogReleaseLinkRow,
    CatalogReleaseRow,
)
from uyemanager.infra.db.discogs.models import (
    DiscogsArtistRow,
    DiscogsLabelRow,
    DiscogsReleaseArtistRow,
    DiscogsReleaseLabelRow,
    DiscogsReleaseRow,
)
from uyemanager.infra.db.models import (
    TaskEntityRow,
    TaskRow,
)

LINKS: dict[CatalogKind, tuple[type[Any], Any]] = {
    CatalogKind.artist: (CatalogArtistLinkRow, CatalogArtistLinkRow.artist_id),
    CatalogKind.label: (CatalogLabelLinkRow, CatalogLabelLinkRow.label_id),
    CatalogKind.release: (CatalogReleaseLinkRow, CatalogReleaseLinkRow.release_id),
}
ENTRIES: dict[CatalogKind, type[CatalogArtistRow | CatalogLabelRow]] = {
    CatalogKind.artist: CatalogArtistRow,
    CatalogKind.label: CatalogLabelRow,
}
# Written into the SQL, so that the planner sees that the partial indexes of the links apply.
PENDING: ColumnElement[str] = literal_column(f"'{LinkStatus.pending.value}'")


def live(link: type[Any]) -> ColumnElement[bool]:
    """Select the links that say what an entry is made of, not the suggestions."""
    found: ColumnElement[bool] = link.status != PENDING
    return found


# The two expressions below are those of the indexes of revision ``ab1200000025``.


def folded(text: SQLColumnExpression[Any]) -> ColumnElement[str]:
    """Return the form names are sorted and compared in."""
    return func.published.fold(text).collate("C")


def words_match(text: SQLColumnExpression[Any], query: str) -> ColumnElement[bool]:
    """Match every word of *query* as the beginning of a word of *text*."""
    words = func.to_tsvector(literal_column("'simple'"), func.published.search_words(text))
    found: ColumnElement[bool] = words.bool_op("@@")(func.published.search_query(query))
    return found


def members(kind: TaskKind, entity: str) -> Any:  # noqa: ANN401
    """Select what a kind of library scan has linked as an item of the library.

    ``entity_id`` is the id in ``spotify``, ``since`` when it entered the library, or when a
    scan first saw it there.
    """
    return (
        select(
            TaskEntityRow.entity_id,
            func.coalesce(
                func.min(TaskEntityRow.added_at), func.min(TaskEntityRow.first_seen_at)
            ).label("since"),
        )
        .join(TaskRow, TaskRow.id == TaskEntityRow.task_id)
        .where(
            TaskEntityRow.role == "member",
            TaskEntityRow.entity_type == entity,
            TaskRow.source == TaskSource.spotify,
            TaskRow.kind == kind,
        )
        .group_by(TaskEntityRow.entity_id)
    )


async def stamps(
    session: AsyncSession, kind: CatalogKind, ids: Collection[int]
) -> dict[int, Stamp]:
    """Say where each entry comes from. *kind* group reads the records of its editions."""
    if not ids:
        return {}
    if kind is CatalogKind.group:
        release, link = CatalogReleaseRow, CatalogReleaseLinkRow
        statement = (
            select(release.group_id, link.source, link.source_key)
            .join(link, link.release_id == release.id)
            .where(release.group_id.in_(ids), live(link))
        )
    else:
        link, column = LINKS[kind]
        statement = select(column, link.source, link.source_key).where(column.in_(ids), live(link))
    records: defaultdict[int, list[tuple[CatalogSource, str]]] = defaultdict(list)
    for entry_id, source, key in await session.execute(statement):
        records[entry_id].append((CatalogSource(source), key))
    dated = await discogs_dates(
        session,
        kind,
        {
            int(key)
            for found in records.values()
            for source, key in found
            if source is CatalogSource.discogs
        },
    )
    result: dict[int, Stamp] = {}
    for entry_id, found in records.items():
        sources = {source for source, _ in found}
        dates = [
            dated[int(key)]
            for source, key in found
            if source is CatalogSource.discogs and int(key) in dated
        ]
        result[entry_id] = Stamp(
            tuple(source for source in CatalogSource if source in sources),
            min(dates) if dates else None,
        )
    return result


async def discogs_dates(
    session: AsyncSession, kind: CatalogKind, ids: Collection[int]
) -> dict[int, datetime]:
    """Return when the data behind Discogs records was fetched.

    An artist or label never fetched itself is known from releases: the oldest of those counts.
    *kind* group and release both take release ids.
    """
    if not ids:
        return {}
    release = DiscogsReleaseRow
    row: Any
    fetched: ColumnElement[Any]
    if kind is CatalogKind.artist:
        row, credit = DiscogsArtistRow, DiscogsReleaseArtistRow
        fetched = func.coalesce(row.fetched_at, _oldest(credit, credit.artist_id == row.id))
    elif kind is CatalogKind.label:
        row, label = DiscogsLabelRow, DiscogsReleaseLabelRow
        fetched = func.coalesce(row.fetched_at, _oldest(label, label.label_id == row.id))
    else:
        row, fetched = release, release.fetched_at.expression
    found = await session.execute(select(row.id, fetched).where(row.id.in_(ids)))
    return {entry_id: at for entry_id, at in found if at is not None}


def _oldest(credit: type[Any], of: ColumnElement[bool]) -> ColumnElement[Any]:
    release = DiscogsReleaseRow
    return (
        select(func.min(release.fetched_at))
        .join(credit, credit.release_id == release.id)
        .where(of)
        .scalar_subquery()
    )


async def named(session: AsyncSession, kind: CatalogKind, ids: Collection[int]) -> dict[int, Named]:
    """Return the artists or labels of these ids, with their names and origin."""
    if not ids:
        return {}
    row = ENTRIES[kind]
    names = await session.execute(select(row.id, row.name).where(row.id.in_(ids)))
    origin = await stamps(session, kind, ids)
    return {
        entry_id: Named(entry_id, name, origin.get(entry_id, Stamp())) for entry_id, name in names
    }


def as_text(column: Any) -> ColumnElement[str]:  # noqa: ANN401
    return cast(column, Text)
