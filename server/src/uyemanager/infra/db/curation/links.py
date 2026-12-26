"""How the rows of the user's data meet the entries of the catalog, and what hiding covers.

An entry has what any of its records has: the records are those its links name, suggestions
not counted. Everything here starts from the user's rows, which are few, never from the catalog.
"""

from typing import Any, NamedTuple

from sqlalchemy import ColumnElement, Select, SQLColumnExpression, and_, select, union

from uyemanager.domain.catalog import (
    CatalogSource,
    LinkStatus,
)
from uyemanager.domain.curation import (
    CurationKind,
    OwnFilter,
    tag_key,
)
from uyemanager.infra.db.catalog.models import (
    CatalogArtistLinkRow,
    CatalogGroupLinkRow,
    CatalogLabelLinkRow,
    CatalogTrackLinkRow,
)
from uyemanager.infra.db.curation.models import (
    CurationMarkRow,
    CurationTagRow,
)


class Links(NamedTuple):
    """The links of one kind: the table, the column of the entry and what leaves suggestions out."""

    row: Any
    entry: Any
    live: tuple[ColumnElement[bool], ...]


def _suggested(row: Any) -> tuple[ColumnElement[bool], ...]:  # noqa: ANN401
    return (row.status != LinkStatus.pending.value,)


LINKS: dict[CurationKind, Links] = {
    CurationKind.artist: Links(
        CatalogArtistLinkRow, CatalogArtistLinkRow.artist_id, _suggested(CatalogArtistLinkRow)
    ),
    CurationKind.label: Links(
        CatalogLabelLinkRow, CatalogLabelLinkRow.label_id, _suggested(CatalogLabelLinkRow)
    ),
    CurationKind.group: Links(
        CatalogGroupLinkRow, CatalogGroupLinkRow.group_id, _suggested(CatalogGroupLinkRow)
    ),
    CurationKind.track: Links(CatalogTrackLinkRow, CatalogTrackLinkRow.track_id, ()),
}


def entries_with(
    kind: CurationKind,
    table: type[CurationMarkRow | CurationTagRow],
    *where: SQLColumnExpression[bool],
) -> Select[Any]:
    """Select ``entry_id`` and the row of *table* of every record of an entry that has one."""
    links = LINKS[kind]
    return (
        select(links.entry.label("entry_id"))
        .select_from(table)
        .join(
            links.row,
            and_(links.row.source == table.source, links.row.source_key == table.source_key),
        )
        .where(table.kind == kind.value, *links.live, *where)
    )


def own_conditions(
    kind: CurationKind,
    entry_id: Any,  # noqa: ANN401
    where: OwnFilter,
) -> list[ColumnElement[bool]]:
    """Say which entries of a list pass the filter; *entry_id* is the id column of the list."""
    marked = entries_with(kind, CurationMarkRow, CurationMarkRow.hidden)
    conditions: list[ColumnElement[bool]] = [
        entry_id.in_(marked) if where.hidden else entry_id.not_in(marked)
    ]
    if where.favourite is not None:
        favourites = entries_with(kind, CurationMarkRow, CurationMarkRow.favourite)
        conditions.append(
            entry_id.in_(favourites) if where.favourite else entry_id.not_in(favourites)
        )
    if where.tag is not None:
        tagged = CurationTagRow.tag_key == tag_key(where.tag)
        conditions.append(entry_id.in_(entries_with(kind, CurationTagRow, tagged)))
    return conditions


def hidden_keys(kind: CurationKind, source: CatalogSource) -> Select[Any]:
    """Select the keys of *source* whose records are hidden, for scans to pass over.

    Those the user's data names, and those that have joined a hidden entry since.
    """
    mark, links = CurationMarkRow, LINKS[kind]
    named = select(mark.source_key).where(
        mark.kind == kind.value, mark.source == source.value, mark.hidden
    )
    joined = select(links.row.source_key).where(
        links.row.source == source.value,
        *links.live,
        links.entry.in_(entries_with(kind, CurationMarkRow, mark.hidden)),
    )
    found = union(named, joined).subquery()
    return select(found.c.source_key)
