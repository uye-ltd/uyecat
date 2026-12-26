"""One search field over the kinds of the catalog, and the way from a source key to an entry."""

from typing import Any

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from uyemanager.domain.browse import (
    Named,
    SearchResults,
    TrackItem,
)
from uyemanager.domain.catalog import (
    CatalogKind,
    SourceKey,
)
from uyemanager.domain.curation import (
    CurationKind,
    OwnFilter,
)
from uyemanager.infra.db.browse.common import (
    ENTRIES,
    LINKS,
    folded,
    live,
    named,
    words_match,
)
from uyemanager.infra.db.browse.lists import (
    release_items,
    track_item,
    track_statement,
)
from uyemanager.infra.db.catalog.models import (
    CatalogGroupLinkRow,
    CatalogGroupRow,
    CatalogTrackRow,
)
from uyemanager.infra.db.curation.links import (
    own_conditions,
)
from uyemanager.infra.db.curation.repository import (
    marks_of,
)

# Sorts after every text that begins with what was typed.
_LAST = "\U0010ffff"
# Tracks are ranked among at most this many matches: a common word matches a third of them.
_RANKED = 1000


async def _by_name(
    session: AsyncSession,
    row: Any,  # noqa: ANN401
    text: ColumnElement[str],
    query: str,
    limit: int,
    *,
    kind: CurationKind,
) -> list[int]:
    """Return names that begin with *query*, the exact one first, then those with its words.

    The first are read off the index in order; only when they are too few is the rest looked at.
    """
    begins = func.published.fold(query)
    name = folded(text)
    shown = own_conditions(kind, row.id, OwnFilter())
    found = list(
        await session.scalars(
            select(row.id)
            .where(name >= begins, name < begins.concat(_LAST), *shown)
            .order_by(name, row.id)
            .limit(limit)
        )
    )
    if len(found) < limit:
        found += await session.scalars(
            select(row.id)
            .where(words_match(text, query), row.id.not_in(found), *shown)
            .order_by(func.length(text), row.id)
            .limit(limit - len(found))
        )
    return found


async def _tracks(session: AsyncSession, query: str, limit: int) -> list[TrackItem]:
    track = CatalogTrackRow
    wanted = func.published.search_query(query)
    matching = (
        select(track.id, track.search)
        .where(
            track.search.bool_op("@@")(wanted),
            *own_conditions(CurationKind.track, track.id, OwnFilter()),
        )
        .limit(_RANKED)
        .subquery()
    )
    best = list(
        await session.scalars(
            select(matching.c.id)
            .order_by(func.ts_rank(matching.c.search, wanted).desc(), matching.c.id)
            .limit(limit)
        )
    )
    rows = {
        row.id: row for row in await session.execute(track_statement().where(track.id.in_(best)))
    }
    marks = await marks_of(session, CurationKind.track, best)
    return [track_item(rows[entry_id], marks.get(entry_id)) for entry_id in best]


async def search(session: AsyncSession, query: str, limit: int) -> SearchResults:
    found: dict[CatalogKind, list[Named]] = {}
    for kind, row in ENTRIES.items():
        ids = await _by_name(
            session, row, row.name.expression, query, limit, kind=CurationKind(kind.value)
        )
        names = await named(session, kind, ids)
        found[kind] = [names[entry_id] for entry_id in ids]
    group = CatalogGroupRow
    groups = await _by_name(
        session, group, group.title.expression, query, limit, kind=CurationKind.group
    )
    return SearchResults(
        artists=found[CatalogKind.artist],
        labels=found[CatalogKind.label],
        releases=await release_items(session, groups),
        tracks=await _tracks(session, query, limit),
    )


async def lookup(session: AsyncSession, kind: CatalogKind, key: SourceKey) -> int | None:
    if kind is CatalogKind.group:
        link: Any = CatalogGroupLinkRow
        column: Any = link.group_id
    else:
        link, column = LINKS[kind]
    found: int | None = await session.scalar(
        select(column).where(link.source == key.source, link.source_key == key.key, live(link))
    )
    return found
