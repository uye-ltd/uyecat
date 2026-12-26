"""How much is stored, from what the database knows about its own tables."""

from datetime import timedelta
from typing import Any, Final

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from uyemanager.domain.browse import (
    Entries,
    Growth,
    Statistics,
    TableSize,
)
from uyemanager.domain.catalog import (
    CatalogKind,
    CatalogSource,
)
from uyemanager.infra.db.browse.common import (
    LINKS,
    live,
)
from uyemanager.infra.db.catalog.models import (
    CatalogArtistRow,
    CatalogGroupLinkRow,
    CatalogGroupRow,
    CatalogLabelRow,
    CatalogTrackRow,
)

_TABLES: Final = text("""
    SELECT n.nspname, c.relname,
           CASE WHEN c.reltuples >= 0 THEN c.reltuples::bigint END,
           pg_total_relation_size(c.oid)
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE c.relkind = 'r'
        AND n.nspname IN ('ops', 'spotify', 'discogs', 'bandcamp', 'catalog', 'curation')
    ORDER BY n.nspname, c.relname
    """)


async def statistics(session: AsyncSession) -> Statistics:
    tables = (await session.execute(_TABLES)).all()
    size: int = await session.scalar(text("SELECT pg_database_size(current_database())")) or 0
    records: dict[CatalogKind, dict[CatalogSource, int]] = {}
    for kind in CatalogKind:
        link: Any = CatalogGroupLinkRow if kind is CatalogKind.group else LINKS[kind][0]
        found = await session.execute(
            select(link.source, func.count()).where(live(link)).group_by(link.source)
        )
        records[kind] = {CatalogSource(source): count for source, count in found}
    counts = [
        await session.scalar(select(func.count()).select_from(row)) or 0
        for row in (CatalogArtistRow, CatalogLabelRow, CatalogGroupRow, CatalogTrackRow)
    ]
    added = {}
    for kind, row in (
        (CatalogKind.artist, CatalogArtistRow),
        (CatalogKind.label, CatalogLabelRow),
        (CatalogKind.group, CatalogGroupRow),
    ):
        week, month = [
            await session.scalar(
                select(func.count())
                .select_from(row)
                .where(row.added_at >= func.now() - timedelta(days=days))
            )
            or 0
            for days in (7, 30)
        ]
        added[kind] = Growth(week, month)
    return Statistics(
        added=added,
        database_bytes=size,
        tables=tuple(TableSize(*row) for row in tables),
        records=records,
        entries=Entries(*counts),
    )
