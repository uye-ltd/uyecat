"""SQL adapter of the catalog build: reads every schema, writes only ``catalog``.

The wanted state of every table is prepared in temporary tables and compared with what is stored
(``differences.py``). A build needs no right but SELECT, INSERT, UPDATE and DELETE, the use of
sequences and temporary tables; what takes the owner of a table is left out for anyone else.
"""

from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Final

import structlog
from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from uyecat.domain.errors import (
    CatalogBusyError,
)
from uyemanager.domain.catalog import (
    BuildState,
    CatalogContent,
    CatalogKind,
    CatalogSource,
    Decision,
    LinkStatus,
    MatchDecision,
    SourceKey,
    SourceSnapshot,
)
from uyemanager.infra.db.bulk import (
    copy_records,
)
from uyemanager.infra.db.catalog.differences import (
    DifferenceWriter,
    next_name,
)
from uyemanager.infra.db.catalog.models import (
    CatalogArtistLinkRow,
    CatalogArtistRow,
    CatalogBuildStateRow,
    CatalogChangeRow,
    CatalogGroupArtistRow,
    CatalogGroupLinkRow,
    CatalogGroupRow,
    CatalogLabelLinkRow,
    CatalogLabelRow,
    CatalogMatchDecisionRow,
    CatalogReleaseLabelRow,
    CatalogReleaseLinkRow,
    CatalogReleaseRow,
)
from uyemanager.infra.db.catalog.sources import (
    SourceReader,
)
from uyemanager.infra.db.models import (
    Base,
)
from uyemanager.utils.timing import (
    log_duration,
)

log = structlog.get_logger(__name__)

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
# Parents come before the tables that refer to them.
_ENTITIES: Final[tuple[type[Base], ...]] = (
    CatalogArtistRow,
    CatalogLabelRow,
    CatalogGroupRow,
    CatalogReleaseRow,
)
_LINK_KEY = ("source", "source_key", "status")
# Per table nobody refers to: columns that nearly tell its rows apart.
_DEPENDENTS: Final[Mapping[type[Base], tuple[str, ...]]] = {
    CatalogGroupArtistRow: ("group_id", "position"),
    CatalogReleaseLabelRow: ("release_id", "position"),
    **{model: _LINK_KEY for model, _ in _LINKS.values()},
}
_LOCK_NOT_AVAILABLE = "55P03"
_PAGE = 50_000

# For the transaction of the build only. The sorts and hashes are over a million rows, and with the
# default work_mem all of them go to disk; the server has other work, hence no more than this.
# Parallel plans take their memory from /dev/shm, of which a container has 64 MB by default.
# Compiling the queries costs more than it saves. The build is one long transaction that pauses
# to think, so limits meant for a web request must not end it.
_SETTINGS = (
    "SET LOCAL work_mem = '64MB'",
    "SET LOCAL max_parallel_workers_per_gather = 0",
    "SET LOCAL jit = off",
    "SET LOCAL lock_timeout = 0",
    "SET LOCAL statement_timeout = 0",
    "SET LOCAL idle_in_transaction_session_timeout = 0",
    "SET LOCAL transaction_timeout = 0",
)

_STAGES = (
    "CREATE TEMPORARY TABLE catalog_stage_releases ("
    " id bigint, group_id bigint, title text, year smallint, barcode text,"
    " discogs_id bigint, spotify_key text, bandcamp_type text, bandcamp_id bigint"
    ") ON COMMIT DROP",
    "CREATE TEMPORARY TABLE catalog_stage_mentions ("
    " kind text, source text, source_key text, release_key text) ON COMMIT DROP",
    "CREATE TEMPORARY TABLE catalog_stage_seen ("
    " kind text, source text, source_key text, first_seen timestamptz, fetched_at timestamptz"
    ") ON COMMIT DROP",
)

_FILL_RELEASES = """
    INSERT INTO next_releases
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

# When every source entity was first seen by a task, and when it was last fetched. Free text, that
# is a Spotify label or a credit on Bandcamp, was seen with the releases that mention it.
_SEEN = (
    """
    INSERT INTO catalog_stage_seen
    WITH seen AS (
        SELECT entity_type, entity_id, min(first_seen_at) AS first_seen
        FROM spotify.task_entities WHERE entity_type IN ('artist', 'album') GROUP BY 1, 2
    )
    SELECT 'artist', 'spotify', x.external_id, s.first_seen, a.fetched_at
    FROM spotify.artists a
    JOIN spotify.artist_external_ids x ON x.artist_id = a.id AND x.source = 'spotify'
    LEFT JOIN seen s ON s.entity_type = 'artist' AND s.entity_id = a.id
    UNION ALL
    SELECT 'release', 'spotify', x.external_id, s.first_seen, a.fetched_at
    FROM spotify.albums a
    JOIN spotify.album_external_ids x ON x.album_id = a.id AND x.source = 'spotify'
    LEFT JOIN seen s ON s.entity_type = 'album' AND s.entity_id = a.id
    """,
    """
    INSERT INTO catalog_stage_seen
    WITH seen AS (
        SELECT entity_type, entity_id, min(first_seen_at) AS first_seen
        FROM discogs.task_entities GROUP BY 1, 2
    ), entity AS (
        SELECT 'artist' AS kind, id, fetched_at FROM discogs.artists
        UNION ALL SELECT 'label', id, fetched_at FROM discogs.labels
        UNION ALL SELECT 'release', id, fetched_at FROM discogs.releases
    )
    SELECT e.kind, 'discogs', e.id::text, s.first_seen, e.fetched_at
    FROM entity e LEFT JOIN seen s ON s.entity_type = e.kind AND s.entity_id = e.id
    """,
    """
    INSERT INTO catalog_stage_seen
    WITH seen AS (
        SELECT entity_type, entity_id, min(first_seen_at) AS first_seen
        FROM bandcamp.task_entities GROUP BY 1, 2
    )
    SELECT 'label', 'bandcamp', 'account:' || a.id, s.first_seen, a.fetched_at
    FROM bandcamp.accounts a LEFT JOIN seen s ON s.entity_type = 'account' AND s.entity_id = a.id
    UNION ALL
    SELECT 'release', 'bandcamp', r.item_type || ':' || r.id, s.first_seen, r.fetched_at
    FROM bandcamp.releases r
    LEFT JOIN seen s ON s.entity_type = r.item_type AND s.entity_id = r.id
    """,
    "ANALYZE catalog_stage_seen",
    """
    INSERT INTO catalog_stage_seen
    SELECT m.kind, m.source, m.source_key, min(s.first_seen), min(s.fetched_at)
    FROM catalog_stage_mentions m
    JOIN catalog_stage_seen s
      ON s.kind = 'release' AND s.source = m.source AND s.source_key = m.release_key
    GROUP BY m.kind, m.source, m.source_key
    """,
    "ANALYZE catalog_stage_seen",
)

# The first sighting never changes. Without one, in data older than the task journal, the date a
# build has given once stays, because a fetch moves `fetched_at`. Before the first build of all the
# stored date is only what the migration has put there.
_DATE = """
    UPDATE next_{table} n
    SET added_at = coalesce(f.first_seen, f.previous, f.fetched_at, now())
    FROM (
        SELECT e.id, min(s.first_seen) AS first_seen, min(o.added_at) AS previous,
               min(s.fetched_at) AS fetched_at
        FROM next_{table} e
        LEFT JOIN next_{links} l ON l.{column} = e.id AND l.status <> 'pending'
        LEFT JOIN catalog_stage_seen s
               ON s.kind = '{kind}' AND s.source = l.source AND s.source_key = l.source_key
        LEFT JOIN catalog.{table} o ON o.id = e.id AND EXISTS (SELECT FROM catalog.build_state)
        GROUP BY e.id
    ) f
    WHERE f.id = n.id
"""
_DATE_GROUPS = """
    UPDATE next_release_groups n
    SET added_at = coalesce(f.added_at, now())
    FROM (
        SELECT g.id, min(r.added_at) AS added_at
        FROM next_release_groups g LEFT JOIN next_releases r ON r.group_id = g.id
        GROUP BY g.id
    ) f
    WHERE f.id = n.id
"""

# Artists heard on a release without being credited for it. Set-based: the track credits are
# the largest source table and never leave the database.
_APPEARANCES = (
    """
    CREATE TEMPORARY TABLE catalog_stage_groups ON COMMIT DROP AS
    SELECT l.source, l.source_key, r.group_id, x.album_id
    FROM next_release_links l
    JOIN next_releases r ON r.id = l.release_id
    LEFT JOIN spotify.album_external_ids x
           ON x.source = 'spotify' AND l.source = 'spotify' AND x.external_id = l.source_key
    WHERE l.status <> 'pending'
    """,
    """
    CREATE TEMPORARY TABLE catalog_stage_artists ON COMMIT DROP AS
    SELECT l.source, l.source_key, l.artist_id, x.artist_id AS spotify_id
    FROM next_artist_links l
    LEFT JOIN spotify.artist_external_ids x
           ON x.source = 'spotify' AND l.source = 'spotify' AND x.external_id = l.source_key
    WHERE l.status <> 'pending'
    """,
    "ANALYZE catalog_stage_groups",
    "ANALYZE catalog_stage_artists",
    "ANALYZE next_group_artists",
)
_INSERT_APPEARANCES = """
    INSERT INTO next_group_artists (group_id, position, artist_id, name, role)
    WITH discogs_heard (release_id, artist_id) AS (
        SELECT ra.release_id, ra.artist_id
        FROM discogs.release_artists ra
        WHERE ra.is_extra AND ra.artist_id IS NOT NULL AND ra.role ILIKE '%featuring%'
        UNION
        SELECT rl.release_id, rl.target_id
        FROM discogs.release_listings rl
        WHERE rl.target_type = 'artist' AND lower(rl.role) IN ('appearance', 'trackappearance')
        UNION
        SELECT r.id, ml.target_id
        FROM discogs.master_listings ml
        JOIN discogs.releases r ON r.master_id = ml.master_id
        WHERE ml.target_type = 'artist' AND lower(ml.role) IN ('appearance', 'trackappearance')
    ), heard AS (
        SELECT g.group_id, a.artist_id
        FROM spotify.album_tracks l
        JOIN catalog_stage_groups g ON g.album_id = l.album_id
        JOIN spotify.track_artists ta ON ta.track_id = l.track_id
        JOIN catalog_stage_artists a ON a.spotify_id = ta.artist_id
        UNION
        SELECT g.group_id, a.artist_id
        FROM spotify.artist_albums aa
        JOIN catalog_stage_groups g ON g.album_id = aa.album_id
        JOIN catalog_stage_artists a ON a.spotify_id = aa.artist_id
        WHERE aa.album_group = 'appears_on'
        UNION
        SELECT g.group_id, a.artist_id
        FROM discogs_heard h
        JOIN catalog_stage_groups g ON g.source = 'discogs' AND g.source_key = h.release_id::text
        JOIN catalog_stage_artists a ON a.source = 'discogs' AND a.source_key = h.artist_id::text
    ), found AS (
        SELECT h.group_id, h.artist_id
        FROM heard h
        LEFT JOIN next_group_artists g
               ON g.group_id = h.group_id AND g.artist_id = h.artist_id
        WHERE g.group_id IS NULL
    ), taken AS (
        SELECT group_id, max(position) AS position FROM next_group_artists GROUP BY group_id
    )
    SELECT f.group_id,
           coalesce(t.position, -1)
               + row_number() OVER (PARTITION BY f.group_id ORDER BY f.artist_id),
           f.artist_id, a.name, 'appearance'
    FROM found f
    JOIN next_artists a ON a.id = f.artist_id
    LEFT JOIN taken t ON t.group_id = f.group_id
"""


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
        self._writer = DifferenceWriter(session)

    async def _run(self, statements: Iterable[str]) -> None:
        for statement in statements:
            await self._session.execute(text(statement))

    async def lock(self) -> None:
        """Take the build lock, then let the first query fix the state that is read.

        The lock is on a table and not an advisory one, because ``LOCK TABLE`` takes no snapshot:
        under REPEATABLE READ the snapshot is of a moment after any previous build has committed.
        It ends with the transaction and blocks no reader. The short timeout instead of NOWAIT is
        for autovacuum, which yields when waited for.
        """
        await self._session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        await self._session.execute(text("SET LOCAL lock_timeout = '5s'"))
        with _busy_on_timeout("another catalog build is running"):
            await self._session.execute(
                text("LOCK TABLE catalog.build_state IN SHARE ROW EXCLUSIVE MODE")
            )
        await self._run(_SETTINGS)

    async def state(self) -> BuildState:
        built = (await self._session.execute(select(CatalogBuildStateRow))).scalar_one_or_none()
        changed = await self._session.scalars(select(CatalogChangeRow.origin).distinct())
        return BuildState(
            rules_version=built.rules_version if built else None,
            built_at=built.built_at if built else None,
            changed=frozenset(changed),
        )

    async def record_build(self, rules_version: int, built_at: datetime) -> None:
        """Forget the changes this transaction can see. Any that came later stay, unseen."""
        await self._session.execute(delete(CatalogChangeRow))
        values = {"rules_version": rules_version, "built_at": built_at}
        await self._session.execute(
            insert(CatalogBuildStateRow)
            .values(id=1, **values)
            .on_conflict_do_update(index_elements=["id"], set_=values)
        )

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
        """Read in pages, by the primary key."""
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

    async def write(self, content: CatalogContent) -> int:
        models = (*_ENTITIES, *_DEPENDENTS)
        with log_duration(log, "stage catalog"):
            for model in models:
                await self._writer.create_next(model)
            await self._run(_STAGES)
            await self._stage(content)
            await self._run((_FILL_RELEASES,))
            await self._run(f"ANALYZE {next_name(model)}" for model in models)
        with log_duration(log, "date catalog"):
            await self._run(_SEEN)
            await self._run(self._dating())
        with log_duration(log, "find appearances"):
            await self._run(_APPEARANCES)
            result = await self._session.execute(text(_INSERT_APPEARANCES))
            appearances = int(getattr(result, "rowcount", 0))
        with log_duration(log, "write catalog"):
            await self._write_differences()
        return appearances

    async def _write_differences(self) -> None:
        written: dict[type[Base], int] = {}
        deleted: dict[type[Base], int] = {}
        for model in _ENTITIES:
            written[model] = await self._writer.upsert(model)
        for model, match_on in _DEPENDENTS.items():
            written[model], deleted[model] = await self._writer.replace_rows(model, match_on)
        # Nothing refers to them any more, so nothing is cascaded to.
        for model in reversed(_ENTITIES):
            deleted[model] = await self._writer.delete_missing(model)
        await self._writer.finish(written, deleted)

    @staticmethod
    def _dating() -> Iterable[str]:
        kinds = {CatalogArtistRow: CatalogKind.artist, CatalogLabelRow: CatalogKind.label}
        for model, kind in (*kinds.items(), (CatalogReleaseRow, CatalogKind.release)):
            links, column = _LINKS[kind]
            yield _DATE.format(
                table=model.__tablename__, links=links.__tablename__, column=column, kind=kind.value
            )
        yield _DATE_GROUPS

    async def _stage(self, content: CatalogContent) -> None:
        await self._copy(
            CatalogArtistRow, ("id", "name"), ((a.id, a.name) for a in content.artists)
        )
        await self._copy(CatalogLabelRow, ("id", "name"), ((e.id, e.name) for e in content.labels))
        await self._copy(
            CatalogGroupRow,
            ("id", "title", "type", "year"),
            ((g.id, g.title, g.type.value, g.year) for g in content.groups),
        )
        await self._stage_releases(content)
        await copy_records(
            self._session,
            "catalog_stage_mentions",
            ("kind", "source", "source_key", "release_key"),
            (
                (m.kind.value, m.source_key.source.value, m.source_key.key, m.release.key)
                for m in content.mentions
            ),
        )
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

    async def _stage_releases(self, content: CatalogContent) -> None:
        """Stage what was decided about releases, to join the source-owned columns in SQL."""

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

        await copy_records(
            self._session,
            "catalog_stage_releases",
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
        await self._run(("ANALYZE catalog_stage_releases",))

    async def _copy(
        self, model: type[Base], columns: Sequence[str], records: Iterable[tuple[object, ...]]
    ) -> None:
        await copy_records(self._session, next_name(model), columns, records)
