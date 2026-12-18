"""SQL adapter of the catalog build: reads every schema, writes only ``catalog``."""

from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Any

from sqlalchemy import Table, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from spotify_scraper.domain.catalog import (
    CatalogContent,
    CatalogKind,
    CatalogSource,
    Decision,
    LinkStatus,
    MatchDecision,
    SourceKey,
    SourceSnapshot,
)
from spotify_scraper.domain.errors import CatalogBusyError
from spotify_scraper.infra.db.catalog.models import (
    CatalogArtistLinkRow,
    CatalogArtistRow,
    CatalogGroupArtistRow,
    CatalogGroupLinkRow,
    CatalogGroupRow,
    CatalogLabelLinkRow,
    CatalogLabelRow,
    CatalogMatchDecisionRow,
    CatalogReleaseLabelRow,
    CatalogReleaseLinkRow,
)
from spotify_scraper.infra.db.catalog.sources import SourceReader
from spotify_scraper.infra.db.models import Base

# Per kind: the link table, its entity column, and the sequence its entity ids come from.
_LINKS: Mapping[CatalogKind, tuple[type[Any], str]] = {
    CatalogKind.artist: (CatalogArtistLinkRow, "artist_id"),
    CatalogKind.label: (CatalogLabelLinkRow, "label_id"),
    CatalogKind.group: (CatalogGroupLinkRow, "group_id"),
    CatalogKind.release: (CatalogReleaseLinkRow, "release_id"),
}
_SEQUENCES: Mapping[CatalogKind, str] = {
    CatalogKind.artist: "catalog.artists_id_seq",
    CatalogKind.label: "catalog.labels_id_seq",
    CatalogKind.group: "catalog.release_groups_id_seq",
    CatalogKind.release: "catalog.releases_id_seq",
}
_LOCK_NOT_AVAILABLE = "55P03"
_PAGE = 50_000

# `match_decisions` is not here, and must never be.
_TRUNCATE = text(
    "TRUNCATE catalog.artist_links, catalog.label_links, catalog.group_links,"
    " catalog.release_links, catalog.group_artists, catalog.release_labels,"
    " catalog.releases, catalog.release_groups, catalog.labels, catalog.artists"
)

_STAGE_RELEASES = text(
    "CREATE TEMPORARY TABLE catalog_stage_releases ("
    " id bigint, group_id bigint, title text, year smallint, barcode text,"
    " discogs_id bigint, spotify_key text, bandcamp_type text, bandcamp_id bigint"
    ") ON COMMIT DROP"
)

_INSERT_RELEASES = text(
    """
    INSERT INTO catalog.releases
        (id, group_id, title, year, barcode, released, country, formats,
         popularity, cover_url, buy_url, tags)
    SELECT s.id, s.group_id, s.title, s.year, s.barcode,
           coalesce(nullif(d.released, ''), a.release_date_raw, b.release_date::text),
           nullif(d.country, ''),
           coalesce((SELECT array_agg(
                         CASE WHEN f.qty > 1 THEN f.qty || 'x' ELSE '' END
                         || array_to_string(f.name || f.descriptions, ', ')
                         ORDER BY f.position)
                     FROM discogs.release_formats f WHERE f.release_id = d.id), '{}'),
           a.popularity,
           (SELECT i.url FROM spotify.album_images i WHERE i.album_id = a.id
            ORDER BY i.position, i.url LIMIT 1),
           nullif(b.url, ''),
           coalesce((SELECT array_agg(t.tag ORDER BY t.position) FROM bandcamp.release_tags t
                     WHERE t.item_type = b.item_type AND t.release_id = b.id), '{}')
    FROM catalog_stage_releases s
    LEFT JOIN discogs.releases d ON d.id = s.discogs_id
    LEFT JOIN spotify.album_external_ids x
           ON x.source = 'spotify' AND x.external_id = s.spotify_key
    LEFT JOIN spotify.albums a ON a.id = x.album_id
    LEFT JOIN bandcamp.releases b ON b.item_type = s.bandcamp_type AND b.id = s.bandcamp_id
    """
)

_ANALYZE = text(
    "ANALYZE catalog.artists, catalog.releases, catalog.group_artists,"
    " catalog.artist_links, catalog.release_links"
)

# Artists heard on a release without being credited for it. Set-based: the track credits are
# the largest source table and never leave the database.
_INSERT_APPEARANCES = text(
    """
    INSERT INTO catalog.group_artists (group_id, position, artist_id, name, role)
    WITH heard (source, release_key, artist_key) AS (
        SELECT 'spotify', ax.external_id, rx.external_id
        FROM spotify.track_artists ta
        JOIN spotify.tracks t ON t.id = ta.track_id
        JOIN spotify.album_external_ids ax ON ax.album_id = t.album_id AND ax.source = 'spotify'
        JOIN spotify.artist_external_ids rx
          ON rx.artist_id = ta.artist_id AND rx.source = 'spotify'
        UNION
        SELECT 'spotify', ax.external_id, rx.external_id
        FROM spotify.artist_albums aa
        JOIN spotify.album_external_ids ax ON ax.album_id = aa.album_id AND ax.source = 'spotify'
        JOIN spotify.artist_external_ids rx
          ON rx.artist_id = aa.artist_id AND rx.source = 'spotify'
        WHERE aa.album_group = 'appears_on'
        UNION
        SELECT 'discogs', ra.release_id::text, ra.artist_id::text
        FROM discogs.release_artists ra
        WHERE ra.is_extra AND ra.artist_id IS NOT NULL AND ra.role ILIKE '%featuring%'
        UNION
        SELECT 'discogs', rl.release_id::text, rl.target_id::text
        FROM discogs.release_listings rl
        WHERE rl.target_type = 'artist' AND lower(rl.role) IN ('appearance', 'trackappearance')
        UNION
        SELECT 'discogs', r.id::text, ml.target_id::text
        FROM discogs.master_listings ml
        JOIN discogs.releases r ON r.master_id = ml.master_id
        WHERE ml.target_type = 'artist' AND lower(ml.role) IN ('appearance', 'trackappearance')
    ), found AS (
        SELECT DISTINCT r.group_id, al.artist_id
        FROM heard h
        JOIN catalog.release_links rl ON rl.source = h.source
         AND rl.source_key = h.release_key AND rl.status <> 'pending'
        JOIN catalog.releases r ON r.id = rl.release_id
        JOIN catalog.artist_links al ON al.source = h.source
         AND al.source_key = h.artist_key AND al.status <> 'pending'
        WHERE NOT EXISTS (
            SELECT 1 FROM catalog.group_artists g
            WHERE g.group_id = r.group_id AND g.artist_id = al.artist_id)
    ), taken AS (
        SELECT group_id, max(position) AS position FROM catalog.group_artists GROUP BY group_id
    )
    SELECT f.group_id,
           coalesce(t.position, -1)
               + row_number() OVER (PARTITION BY f.group_id ORDER BY f.artist_id),
           f.artist_id, a.name, 'appearance'
    FROM found f
    JOIN catalog.artists a ON a.id = f.artist_id
    LEFT JOIN taken t ON t.group_id = f.group_id
    """
)


@contextmanager
def _busy_on_timeout(message: str) -> Iterator[None]:
    """Report a lock timeout as an ordinary condition; let any other failure through."""
    try:
        yield
    except DBAPIError as error:
        if getattr(error.orig, "sqlstate", None) == _LOCK_NOT_AVAILABLE:
            raise CatalogBusyError(message) from error
        raise


class SqlAlchemyCatalogStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def lock(self) -> None:
        """Take the build lock, then let the first query fix the state that is read.

        ``LOCK TABLE`` takes no snapshot, so under REPEATABLE READ the snapshot is of a moment
        after any previous build has committed. Readers are not blocked until the write, which
        in turn waits for those still reading, but not forever. The short timeout instead of
        NOWAIT is for autovacuum, which yields when waited for.
        """
        await self._session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        await self._session.execute(text("SET LOCAL lock_timeout = '5s'"))
        with _busy_on_timeout("another catalog build is running"):
            await self._session.execute(
                text("LOCK TABLE catalog.artists IN SHARE ROW EXCLUSIVE MODE")
            )
        await self._session.execute(text("SET LOCAL lock_timeout = '60s'"))

    async def load_snapshot(self) -> SourceSnapshot:
        return await SourceReader(self._session).read()

    async def load_decisions(self) -> Sequence[MatchDecision]:
        rows = (await self._session.execute(select(CatalogMatchDecisionRow))).scalars()
        return [
            MatchDecision(
                kind=CatalogKind(row.entity_type),
                left=SourceKey(CatalogSource(row.left_source), row.left_key),
                right=SourceKey(CatalogSource(row.right_source), row.right_key),
                decision=Decision(row.decision),
            )
            for row in rows
        ]

    async def load_ids(self, kind: CatalogKind) -> Mapping[SourceKey, int]:
        """Read in pages, not with a cursor: an open one would block the later TRUNCATE."""
        model, column = _LINKS[kind]
        ids: dict[SourceKey, int] = {}
        last = 0
        while True:
            rows = (
                await self._session.execute(
                    select(model.id, model.source, model.source_key, getattr(model, column))
                    .where(model.id > last, model.status != LinkStatus.pending.value)
                    .order_by(model.id)
                    .limit(_PAGE)
                )
            ).all()
            if not rows:
                return ids
            for last, source, key, entity_id in rows:  # noqa: B007
                ids[SourceKey(CatalogSource(source), key)] = entity_id

    async def new_ids(self, kind: CatalogKind, count: int) -> Sequence[int]:
        if not count:
            return []
        ids = await self._session.scalars(
            text("SELECT nextval(CAST(:name AS regclass)) FROM generate_series(1, :count)"),
            {"name": _SEQUENCES[kind], "count": count},
        )
        return sorted(ids)

    async def replace(self, content: CatalogContent) -> int:
        with _busy_on_timeout("something keeps reading the catalog; try again later"):
            await self._session.execute(_TRUNCATE)
        await self._copy(
            CatalogArtistRow, ("id", "name"), ((a.id, a.name) for a in content.artists)
        )
        await self._copy(CatalogLabelRow, ("id", "name"), ((e.id, e.name) for e in content.labels))
        await self._copy(
            CatalogGroupRow,
            ("id", "title", "type", "year"),
            ((g.id, g.title, g.type.value, g.year) for g in content.groups),
        )
        await self._write_releases(content)
        await self._copy(
            CatalogGroupArtistRow,
            ("group_id", "position", "artist_id", "name", "role"),
            (
                (c.group_id, c.position, c.artist_id, c.name, c.role.value)
                for c in content.group_artists
            ),
        )
        await self._copy(
            CatalogReleaseLabelRow,
            ("release_id", "position", "label_id", "catno", "source"),
            (
                (c.release_id, c.position, c.label_id, c.catno, c.source.value)
                for c in content.release_labels
            ),
        )
        for kind, (model, column) in _LINKS.items():
            await self._copy(
                model,
                (
                    "source",
                    "source_key",
                    column,
                    "method",
                    "confidence",
                    "status",
                    "matched_source",
                    "matched_key",
                ),
                (
                    (
                        link.source_key.source.value,
                        link.source_key.key,
                        link.entity_id,
                        link.method.value,
                        link.confidence,
                        link.status.value,
                        link.matched.source.value if link.matched else None,
                        link.matched.key if link.matched else None,
                    )
                    for link in content.links[kind]
                ),
            )
        await self._session.execute(_ANALYZE)
        result = await self._session.execute(_INSERT_APPEARANCES)
        return int(getattr(result, "rowcount", 0))

    async def _write_releases(self, content: CatalogContent) -> None:
        """Write releases through a staging table, to join the source-owned columns in SQL."""
        await self._session.execute(_STAGE_RELEASES)

        def records() -> Iterable[tuple[object, ...]]:
            for release in content.releases:
                discogs = release.origins.get(CatalogSource.discogs)
                item_type, _, item_id = release.origins.get(CatalogSource.bandcamp, "").partition(
                    ":"
                )
                yield (
                    release.id,
                    release.group_id,
                    release.title,
                    release.year,
                    release.barcode,
                    int(discogs) if discogs else None,
                    release.origins.get(CatalogSource.spotify),
                    item_type or None,
                    int(item_id) if item_id else None,
                )

        await self._copy_records(
            "catalog_stage_releases",
            None,
            (
                "id",
                "group_id",
                "title",
                "year",
                "barcode",
                "discogs_id",
                "spotify_key",
                "bandcamp_type",
                "bandcamp_id",
            ),
            records(),
        )
        await self._session.execute(text("ANALYZE catalog_stage_releases"))
        await self._session.execute(_INSERT_RELEASES)

    async def _copy(
        self, model: type[Base], columns: Sequence[str], records: Iterable[tuple[object, ...]]
    ) -> None:
        table = model.__table__
        assert isinstance(table, Table)
        await self._copy_records(table.name, table.schema, columns, records)

    async def _copy_records(
        self,
        table: str,
        schema: str | None,
        columns: Sequence[str],
        records: Iterable[tuple[object, ...]],
    ) -> None:
        """COPY inside the session's transaction. Millions of rows make INSERT too slow."""
        connection = await self._session.connection()
        raw = await connection.get_raw_connection()
        driver: Any = raw.driver_connection
        await driver.copy_records_to_table(
            table, schema_name=schema, columns=list(columns), records=records
        )
