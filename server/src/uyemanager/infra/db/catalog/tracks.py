"""SQL adapter of the consolidated tracks. Reads ``spotify`` and ``bandcamp`` only.

**Discogs data must never get here**: these tables are for display. So nothing below may read
``discogs`` or the tables of ``catalog`` without ``track`` in their name, whose names and titles
may come from it; only catalog ids are taken over, from the caller.

Everything is prepared in temporary tables and written by ``differences.py``. The temporary tables
are not indexed: they are read whole. The tracks are read with a cursor that stays open while the
results are copied back on the same connection, which PostgreSQL allows.

The search column is the most expensive to compute, and depends on nothing but three names. Where
the stored row was made of the same ones, it is NULL in the temporary table: "as it is".
"""

from collections.abc import AsyncGenerator, Iterable, Mapping, Sequence
from datetime import datetime
from itertools import groupby
from typing import Any, Final

import structlog
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from uyecat.domain.bandcamp import (
    BandcampItemType,
)
from uyemanager.domain.catalog import (
    CatalogSource,
    MatchMethod,
    SourceKey,
    TrackAssignment,
    TrackClaim,
    TrackRelease,
)
from uyemanager.domain.track_matching import (
    TrackRecord,
)
from uyemanager.infra.db.bandcamp.models import (
    BandcampAccountRow,
    BandcampReleaseRow,
    BandcampTaskEntityRow,
    BandcampTrackRow,
)
from uyemanager.infra.db.bulk import (
    copy_records,
)
from uyemanager.infra.db.catalog.differences import (
    DifferenceWriter,
)
from uyemanager.infra.db.catalog.models import (
    CatalogTrackFacetRow,
    CatalogTrackLinkRow,
    CatalogTrackReleaseItemRow,
    CatalogTrackReleaseRow,
    CatalogTrackRow,
)
from uyemanager.infra.db.catalog.sources import (
    bandcamp_artist,
)
from uyemanager.infra.db.models import (
    Base,
)
from uyemanager.utils.timing import (
    log_duration,
)

log = structlog.get_logger(__name__)

_PAGE = 5000

# Parents come before the tables that refer to them. None has a second unique constraint.
_TABLES: Final[tuple[type[Base], ...]] = (
    CatalogTrackRow,
    CatalogTrackReleaseRow,
    CatalogTrackLinkRow,
    CatalogTrackReleaseItemRow,
    CatalogTrackFacetRow,
)

# The list spares the GIN indexes a merge for every few thousand rows of the first build. It is
# emptied at the end, since every search has to read it through. Only the owner may do that, so
# for any other role the list keeps its usual size, and autovacuum empties it.
_LONG_PENDING_LIST = "SET LOCAL gin_pending_list_limit = '64MB'"
_MERGE_PENDING = """
    SELECT gin_clean_pending_list(i.indexrelid)
    FROM pg_index i
    JOIN pg_class c ON c.oid = i.indexrelid
    JOIN pg_am a ON a.oid = c.relam
    WHERE a.amname = 'gin'
      AND i.indrelid IN ('catalog.tracks'::regclass, 'catalog.track_releases'::regclass)
"""

_STAGES = (
    "CREATE TEMPORARY TABLE track_stage_artists (source text, source_key text, artist_id bigint)"
    " ON COMMIT DROP",
    "CREATE TEMPORARY TABLE track_stage_releases (source text, source_key text, release_id bigint,"
    " group_id bigint, type text, year smallint, label text, label_key text) ON COMMIT DROP",
    # One row per source track. `id` is that of `spotify.tracks`, or negative for Bandcamp: a
    # million rows are joined faster by a number than by a text key. `artist` is the first credit
    # without its guests.
    "CREATE TEMPORARY TABLE track_stage_tracks (id bigint, source text, source_key text,"
    " artist_id bigint,"
    " title text, artist text, artists text[], duration_ms integer, isrc text, explicit boolean,"
    " first_seen timestamptz, fetched_at timestamptz) ON COMMIT DROP",
    "CREATE TEMPORARY TABLE track_stage_items (source text, release_key text, position integer,"
    " disc_number integer, track_number integer, stage_id bigint) ON COMMIT DROP",
    "CREATE TEMPORARY TABLE track_stage_placed (cluster integer, source text, source_key text,"
    " method text, isrc text) ON COMMIT DROP",
    "CREATE TEMPORARY TABLE track_stage_clusters (cluster integer, stage_id bigint, method text,"
    " isrc text) ON COMMIT DROP",
)

_SPOTIFY_TRACKS = """
    WITH credit AS (
        SELECT c.track_id,
               (array_agg(a.name ORDER BY c.position, c.artist_id))[1] AS first_name,
               (array_agg(x.external_id ORDER BY c.position, c.artist_id))[1] AS first_key,
               array_agg(a.name ORDER BY c.position, c.artist_id)
                   FILTER (WHERE a.name <> '') AS names
        FROM spotify.track_artists c
        JOIN spotify.artists a ON a.id = c.artist_id
        LEFT JOIN spotify.artist_external_ids x ON x.artist_id = a.id AND x.source = 'spotify'
        GROUP BY c.track_id
    )
    INSERT INTO track_stage_tracks
    SELECT t.id, 'spotify', x.external_id, s.artist_id, btrim(t.name), coalesce(c.first_name, ''),
           coalesce(c.names, '{}'), nullif(t.duration_ms, 0), t.isrc, t.explicit,
           seen.first_seen, t.fetched_at
    FROM spotify.tracks t
    JOIN spotify.track_external_ids x ON x.track_id = t.id AND x.source = 'spotify'
    LEFT JOIN credit c ON c.track_id = t.id
    LEFT JOIN track_stage_artists s ON s.source = 'spotify' AND s.source_key = c.first_key
    LEFT JOIN (
        SELECT entity_id, min(first_seen_at) AS first_seen
        FROM spotify.task_entities WHERE entity_type = 'track' GROUP BY entity_id
    ) seen ON seen.entity_id = t.id
    WHERE btrim(t.name) <> ''
"""

_SPOTIFY_ITEMS = """
    INSERT INTO track_stage_items
    SELECT 'spotify', r.source_key,
           row_number() OVER (
               PARTITION BY r.source_key
               ORDER BY l.disc_number, l.track_number, t.source_key COLLATE "C"),
           l.disc_number, l.track_number, t.id
    FROM track_stage_releases r
    JOIN spotify.album_external_ids ax ON ax.source = 'spotify' AND ax.external_id = r.source_key
    JOIN spotify.album_tracks l ON l.album_id = ax.album_id
    JOIN track_stage_tracks t ON t.id = l.track_id
    WHERE r.source = 'spotify'
"""

# Two thirds of the tracks have nothing to be compared with, and are recordings of their own without
# a look at their titles. It takes the same code or, inside Spotify, the same duration to be joined
# (``domain/track_matching.py``); with Bandcamp a similar duration, so artists who are on both are
# left out. So is a code in another form, which only Python knows how to read.
_PLACE_ALONE = r"""
    INSERT INTO track_stage_clusters
    WITH candidate AS (
        SELECT id, source, coalesce(artist_id, 0) AS artist_id, duration_ms, isrc,
               upper(translate(isrc, ' -', '')) AS code
        FROM track_stage_tracks
    ), alike AS (
        SELECT artist_id, duration_ms FROM candidate
        WHERE duration_ms IS NOT NULL GROUP BY artist_id, duration_ms HAVING count(*) > 1
    ), coded AS (
        SELECT artist_id, code FROM candidate
        WHERE code IS NOT NULL GROUP BY artist_id, code HAVING count(*) > 1
    )
    SELECT -row_number() OVER (), c.id, 'origin', c.isrc
    FROM candidate c
    WHERE c.source = 'spotify'
      AND (c.isrc IS NULL OR c.isrc COLLATE "C" ~ '^[A-Z]{2}[A-Z0-9]{3}[0-9]{7}$')
      AND NOT EXISTS (SELECT FROM alike a
                      WHERE a.artist_id = c.artist_id AND a.duration_ms = c.duration_ms)
      AND NOT EXISTS (SELECT FROM coded a WHERE a.artist_id = c.artist_id AND a.code = c.code)
      AND c.artist_id NOT IN (SELECT artist_id FROM candidate WHERE source = 'bandcamp')
"""

_READ_BY_ARTIST = """
    SELECT artist_id, source, source_key, title, artist, duration_ms, isrc, explicit
    FROM track_stage_tracks t
    WHERE NOT EXISTS (SELECT FROM track_stage_clusters c WHERE c.stage_id = t.id)
    ORDER BY artist_id
"""

_COLLECT_PLACED = """
    INSERT INTO track_stage_clusters
    SELECT p.cluster, t.id, p.method, p.isrc
    FROM track_stage_placed p
    JOIN track_stage_tracks t ON t.source = p.source AND t.source_key = p.source_key
"""

# A claim is an id some member of a recording had before. Nobody else wants an id that is claimed
# once by a recording with one claim, so it is kept without a closer look.
_CLAIMS = (
    """
    CREATE TEMPORARY TABLE track_stage_claims ON COMMIT DROP AS
    SELECT cluster, track_id,
           count(*) OVER (PARTITION BY cluster) > 1
               OR count(*) OVER (PARTITION BY track_id) > 1 AS contested
    FROM (
        SELECT DISTINCT s.cluster, l.track_id
        FROM track_stage_clusters s
        JOIN track_stage_tracks t ON t.id = s.stage_id
        JOIN catalog.track_links l ON l.source = t.source AND l.source_key = t.source_key
    ) claim
    """,
    """
    CREATE TEMPORARY TABLE track_stage_ids ON COMMIT DROP AS
    SELECT cluster, track_id FROM track_stage_claims WHERE NOT contested
    """,
)
_CONTESTED = """
    SELECT s.cluster, t.source, t.source_key, l.track_id
    FROM track_stage_clusters s
    JOIN track_stage_tracks t ON t.id = s.stage_id
    LEFT JOIN catalog.track_links l ON l.source = t.source AND l.source_key = t.source_key
    WHERE s.cluster IN (SELECT cluster FROM track_stage_claims WHERE contested)
"""
_NEW_IDS = """
    INSERT INTO track_stage_ids
    SELECT cluster, nextval('catalog.tracks_id_seq')
    FROM (
        SELECT DISTINCT cluster FROM track_stage_clusters
        EXCEPT SELECT cluster FROM track_stage_ids
        ORDER BY cluster
    ) missing
"""

_FILL = (
    """
    CREATE TEMPORARY TABLE track_stage_members ON COMMIT DROP AS
    SELECT s.stage_id, t.source, t.source_key, i.track_id, s.method, s.isrc, t.first_seen,
           t.fetched_at
    FROM track_stage_clusters s
    JOIN track_stage_ids i ON i.cluster = s.cluster
    JOIN track_stage_tracks t ON t.id = s.stage_id
    """,
    "ANALYZE track_stage_members",
    """
    INSERT INTO next_track_release_items
    SELECT i.source, i.release_key, i.position, i.disc_number, i.track_number, m.source_key,
           m.track_id
    FROM track_stage_items i
    JOIN track_stage_members m ON m.stage_id = i.stage_id
    """,
    "ANALYZE next_track_release_items",
    # `source_id` is the album id, to look its artists and images up.
    """
    CREATE TEMPORARY TABLE track_stage_facts ON COMMIT DROP AS
    SELECT r.source, r.source_key, btrim(a.name) AS title, a.id AS source_id,
           nullif(nullif(btrim(a.release_date_raw), ''), '0000') AS released,
           coalesce(nullif(btrim(a.label), ''), r.label) AS label,
           (SELECT i.url FROM spotify.album_images i WHERE i.album_id = a.id
            ORDER BY i.position, i.url LIMIT 1) AS cover_url,
           x.external_url AS url, nullif(a.total_tracks, 0) AS total_tracks,
           coalesce((SELECT array_agg(n.name ORDER BY c.position, c.artist_id)
                     FROM spotify.album_artists c JOIN spotify.artists n ON n.id = c.artist_id
                     WHERE c.album_id = a.id AND n.name <> ''), '{}') AS artists
    FROM track_stage_releases r
    JOIN spotify.album_external_ids x ON x.source = 'spotify' AND x.external_id = r.source_key
    JOIN spotify.albums a ON a.id = x.album_id
    WHERE r.source = 'spotify'
    """,
    # The address Bandcamp pages give for the 700 pixel cover (`og:image`), ids padded to ten
    # digits. The listing on a Bandcamp page is complete, so its length is the total.
    """
    INSERT INTO track_stage_facts
    SELECT r.source, r.source_key, btrim(b.title), NULL, b.release_date::text, r.label,
           'https://f4.bcbits.com/img/a' || lpad(b.art_id::text, 10, '0') || '_5.jpg',
           nullif(b.url, ''),
           (SELECT nullif(count(*), 0) FROM bandcamp.tracks t
            WHERE t.item_type = b.item_type AND t.release_id = b.id),
           array_remove(ARRAY[coalesce(
               nullif(btrim(b.artist), ''),
               CASE WHEN NOT s.is_label THEN nullif(btrim(s.name), '') END)], NULL)
    FROM track_stage_releases r
    JOIN bandcamp.releases b ON r.source_key = b.item_type || ':' || b.id
    JOIN bandcamp.accounts s ON s.id = b.account_id
    WHERE r.source = 'bandcamp'
    """,
    # Spotify knows genres of artists, Bandcamp tags of releases.
    """
    CREATE TEMPORARY TABLE track_stage_genres ON COMMIT DROP AS
    SELECT g.artist_id, published.fold(btrim(n.name)) AS key, btrim(n.name) AS name
    FROM spotify.artist_genres g JOIN spotify.genres n ON n.id = g.genre_id
    WHERE btrim(n.name) <> ''
    """,
    """
    CREATE TEMPORARY TABLE track_stage_release_tags ON COMMIT DROP AS
    SELECT f.source, f.source_key, g.key, g.name
    FROM track_stage_facts f
    JOIN spotify.album_artists c ON c.album_id = f.source_id
    JOIN track_stage_genres g ON g.artist_id = c.artist_id
    WHERE f.source = 'spotify'
    UNION
    SELECT r.source, r.source_key, published.fold(btrim(t.tag)), btrim(t.tag)
    FROM track_stage_releases r
    JOIN bandcamp.release_tags t ON r.source_key = t.item_type || ':' || t.release_id
    WHERE r.source = 'bandcamp' AND btrim(t.tag) <> ''
    """,
    """
    CREATE TEMPORARY TABLE track_stage_tags ON COMMIT DROP AS
    SELECT m.track_id, g.key, g.name
    FROM track_stage_members m
    JOIN spotify.track_artists c ON c.track_id = m.stage_id
    JOIN track_stage_genres g ON g.artist_id = c.artist_id
    WHERE m.source = 'spotify'
    UNION
    SELECT i.track_id, t.key, t.name
    FROM next_track_release_items i
    JOIN track_stage_release_tags t ON t.source = i.source AND t.source_key = i.release_key
    WHERE i.source = 'bandcamp'
    """,
    "ANALYZE track_stage_facts",
    # The main copy of a group is a complete one if there is any, then the earliest.
    """
    INSERT INTO next_track_releases
        (source, source_key, release_id, group_id, is_main, title, artists, type, released, year,
         label, label_key, cover_url, url, track_count, total_tracks, duration_ms, tags, search)
    SELECT r.source, r.source_key, r.release_id, r.group_id,
           row_number() OVER (
               PARTITION BY r.group_id
               ORDER BY r.source = 'spotify' DESC,
                        coalesce(i.track_count, 0) >= coalesce(f.total_tracks, 1) DESC,
                        f.released COLLATE "C" NULLS LAST, r.source_key COLLATE "C") = 1,
           f.title, f.artists, r.type, f.released, r.year,
           CASE WHEN r.label_key <> '' THEN f.label END, nullif(r.label_key, ''),
           f.cover_url, f.url, coalesce(i.track_count, 0), f.total_tracks, i.duration_ms,
           coalesce(t.tags, '{}'),
           CASE WHEN p.title = f.title AND p.artists = f.artists THEN NULL ELSE
               setweight(to_tsvector('simple', published.search_words(f.title)), 'A')
               || setweight(to_tsvector('simple', published.search_words(
                      array_to_string(f.artists, ' '))), 'B') END
    FROM track_stage_releases r
    JOIN track_stage_facts f ON f.source = r.source AND f.source_key = r.source_key
    LEFT JOIN (
        SELECT i.source, i.release_key, count(*) AS track_count,
               CASE WHEN bool_and(t.duration_ms IS NOT NULL) THEN sum(t.duration_ms) END
                   AS duration_ms
        FROM track_stage_items i
        JOIN track_stage_tracks t ON t.id = i.stage_id
        GROUP BY i.source, i.release_key
    ) i ON i.source = r.source AND i.release_key = r.source_key
    LEFT JOIN (
        SELECT source, source_key, array_agg(DISTINCT key ORDER BY key) AS tags
        FROM track_stage_release_tags GROUP BY source, source_key
    ) t ON t.source = r.source AND t.source_key = r.source_key
    LEFT JOIN catalog.track_releases p
           ON :reuse_search AND p.source = r.source AND p.source_key = r.source_key
    """,
    "ANALYZE next_track_releases",
    # The release a recording is shown with, and with it the source track that represents it.
    """
    CREATE TEMPORARY TABLE track_stage_origins ON COMMIT DROP AS
    SELECT DISTINCT ON (m.track_id)
           m.track_id, m.stage_id, r.source_key AS release_key, r.title AS release
    FROM track_stage_members m
    LEFT JOIN track_stage_items i ON i.stage_id = m.stage_id
    LEFT JOIN next_track_releases r ON r.source = i.source AND r.source_key = i.release_key
    ORDER BY m.track_id, m.source = 'spotify' DESC, r.source_key IS NULL, r.type = 'compilation',
             r.released COLLATE "C" NULLS LAST, r.source_key COLLATE "C", m.source_key COLLATE "C"
    """,
    "ANALYZE track_stage_origins",
    """
    INSERT INTO next_tracks
        (id, source, source_key, title, artists, duration_ms, isrc, explicit, year,
         release_source, release_key, tags, label_keys, search, added_at)
    SELECT o.track_id, t.source, t.source_key, t.title, t.artists, t.duration_ms, c.isrc,
           t.explicit, r.year, CASE WHEN o.release_key IS NOT NULL THEN t.source END,
           o.release_key, coalesce(g.tags, '{}'), coalesce(r.label_keys, '{}'),
           CASE WHEN :reuse_search AND p.title = t.title AND p.artists = t.artists
                     AND pr.title IS NOT DISTINCT FROM o.release THEN NULL ELSE
               setweight(to_tsvector('simple', published.search_words(t.title)), 'A')
               || setweight(to_tsvector('simple', published.search_words(
                      array_to_string(t.artists, ' '))), 'B')
               || setweight(to_tsvector('simple', published.search_words(
                      coalesce(o.release, ''))), 'C') END,
           -- As for the other tables, see `_DATE` in repository.py.
           coalesce(c.first_seen,
                    CASE WHEN EXISTS (SELECT FROM catalog.build_state) THEN p.added_at END,
                    c.fetched_at, now())
    FROM track_stage_origins o
    JOIN track_stage_tracks t ON t.id = o.stage_id
    JOIN (
        SELECT track_id, max(isrc) AS isrc, min(first_seen) AS first_seen,
               min(fetched_at) AS fetched_at
        FROM track_stage_members GROUP BY track_id
    ) c ON c.track_id = o.track_id
    LEFT JOIN catalog.tracks p ON p.id = o.track_id
    LEFT JOIN catalog.track_releases pr
           ON pr.source = p.release_source AND pr.source_key = p.release_key
    LEFT JOIN (
        SELECT i.track_id, min(r.year) AS year,
               array_agg(DISTINCT r.label_key ORDER BY r.label_key)
                   FILTER (WHERE r.label_key IS NOT NULL) AS label_keys
        FROM next_track_release_items i
        JOIN next_track_releases r ON r.source = i.source AND r.source_key = i.release_key
        GROUP BY i.track_id
    ) r ON r.track_id = o.track_id
    LEFT JOIN (
        SELECT track_id, array_agg(DISTINCT key ORDER BY key) AS tags
        FROM track_stage_tags GROUP BY track_id
    ) g ON g.track_id = o.track_id
    """,
    """
    INSERT INTO next_track_links
    SELECT m.source, m.source_key, m.track_id, CASE WHEN o.track_id IS NULL THEN m.method
                                                    ELSE 'origin' END
    FROM track_stage_members m
    LEFT JOIN track_stage_origins o ON o.stage_id = m.stage_id
    """,
    """
    INSERT INTO next_track_facets
    WITH spelling AS (
        SELECT 'tag' AS kind, key, name, count(*) AS uses FROM track_stage_tags GROUP BY key, name
        UNION ALL
        SELECT 'label', label_key, label, count(*)
        FROM next_track_releases WHERE label_key IS NOT NULL GROUP BY label_key, label
    ), used AS (
        SELECT 'tag' AS kind, key, count(*) AS tracks
        FROM next_tracks, unnest(tags) key GROUP BY key
        UNION ALL
        SELECT 'label', key, count(*) FROM next_tracks, unnest(label_keys) key GROUP BY key
    )
    SELECT DISTINCT ON (kind, key) kind, key, spelling.name, used.tracks
    FROM spelling JOIN used USING (kind, key)
    ORDER BY kind, key, spelling.uses DESC, spelling.name COLLATE "C"
    """,
)

_COUNTERS = """
    SELECT (SELECT count(*) FROM catalog.tracks) AS tracks,
           (SELECT count(*) FROM catalog.track_releases) AS track_releases,
           count(*) AS track_sources,
           count(*) FILTER (WHERE method = 'isrc') AS tracks_linked_by_isrc,
           count(*) FILTER (WHERE method = 'artist_title_duration')
               AS tracks_linked_by_artist_title_duration
    FROM catalog.track_links
"""


class SqlAlchemyTrackStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

        self._writer = DifferenceWriter(session)

    async def _run(self, statements: Iterable[str], **values: bool) -> None:
        for statement in statements:
            used = {name: value for name, value in values.items() if f":{name}" in statement}
            await self._session.execute(text(statement), used)

    async def prepare(
        self, artist_ids: Mapping[SourceKey, int], releases: Iterable[TrackRelease]
    ) -> None:
        await self._run(_STAGES)
        await copy_records(
            self._session,
            "track_stage_artists",
            ("source", "source_key", "artist_id"),
            ((key.source.value, key.key, artist_id) for key, artist_id in artist_ids.items()),
        )
        await copy_records(
            self._session,
            "track_stage_releases",
            (
                "source",
                "source_key",
                "release_id",
                "group_id",
                "type",
                "year",
                "label",
                "label_key",
            ),
            (
                (
                    release.key.source.value,
                    release.key.key,
                    release.release_id,
                    release.group_id,
                    release.type.value,
                    release.year,
                    release.label,
                    release.label_key,
                )
                for release in releases
            ),
        )
        await self._run(("ANALYZE track_stage_artists", "ANALYZE track_stage_releases"))
        await self._run((_SPOTIFY_TRACKS,))
        await self._bandcamp_tracks(artist_ids)
        await self._run(("ANALYZE track_stage_tracks", _SPOTIFY_ITEMS, _PLACE_ALONE))
        await self._run(("ANALYZE track_stage_clusters",))

    async def _bandcamp_tracks(self, artist_ids: Mapping[SourceKey, int]) -> None:
        """Stage Bandcamp tracks. In Python, since an artist's key is a normalized name."""
        track, release, account = BandcampTrackRow, BandcampReleaseRow, BandcampAccountRow
        entity = BandcampTaskEntityRow
        # A track has no history of its own, only its release has.
        first_seen = (
            select(func.min(entity.first_seen_at))
            .where(entity.entity_type == release.item_type, entity.entity_id == release.id)
            .scalar_subquery()
        )
        rows = await self._session.stream(
            select(
                track.item_type,
                track.release_id,
                track.sequence,
                track.track_id,
                track.number,
                track.title,
                track.artist,
                track.isrc,
                track.duration_seconds,
                release.account_id,
                release.artist.label("release_artist"),
                account.name.label("account_name"),
                account.is_label,
                first_seen.label("first_seen"),
                release.fetched_at,
            )
            .join(
                release,
                (release.item_type == track.item_type) & (release.id == track.release_id),
            )
            .join(account, account.id == release.account_id)
            .where(release.is_stub.is_(False), release.title != "")
            # A track that is on several releases is taken as the first of them describes it.
            .order_by(track.item_type, track.release_id, track.sequence)
            .execution_options(yield_per=_PAGE)
        )
        tracks: dict[str, tuple[object, ...]] = {}
        seen: dict[str, tuple[datetime | None, datetime | None]] = {}
        items: list[tuple[object, ...]] = []
        source = CatalogSource.bandcamp.value
        positions: dict[str, int] = {}
        async for row in rows:
            if not row.title.strip():
                continue
            # A release of the type "track" holds that track itself.
            itself = row.release_id if row.item_type == BandcampItemType.track else None
            track_id = row.track_id or itself
            key = f"track:{track_id}" if track_id else f"album:{row.release_id}:{row.sequence}"
            release_key = f"{row.item_type}:{row.release_id}"
            positions[release_key] = position = positions.get(release_key, 0) + 1
            number = row.number or position
            known = seen.get(key, (None, None))
            seen[key] = _earlier(known[0], row.first_seen), _earlier(known[1], row.fetched_at)
            own_name = "" if row.is_label else row.account_name
            credit = row.artist.strip() or row.release_artist.strip() or own_name.strip()
            name, artist_key = bandcamp_artist(row.account_id, credit) or ("", None)
            tracks.setdefault(
                key,
                (
                    -1 - len(tracks),
                    source,
                    key,
                    artist_ids.get(artist_key) if artist_key else None,
                    row.title.strip(),
                    name,
                    [credit] if credit else [],
                    row.duration_seconds * 1000 if row.duration_seconds else None,
                    row.isrc or None,
                    None,
                ),
            )
            items.append((source, release_key, position, 1, number, tracks[key][0]))
        await copy_records(
            self._session,
            "track_stage_tracks",
            (
                "id",
                "source",
                "source_key",
                "artist_id",
                "title",
                "artist",
                "artists",
                "duration_ms",
                "isrc",
                "explicit",
                "first_seen",
                "fetched_at",
            ),
            ((*track, *seen[key]) for key, track in tracks.items()),
        )
        await copy_records(
            self._session,
            "track_stage_items",
            ("source", "release_key", "position", "disc_number", "track_number", "stage_id"),
            items,
        )

    async def by_artist(self) -> AsyncGenerator[Sequence[TrackRecord]]:
        rows = await self._session.stream(text(_READ_BY_ARTIST).execution_options(yield_per=_PAGE))
        try:
            artist_id: int | None = None
            tracks: list[TrackRecord] = []
            async for page in rows.partitions(_PAGE):
                for current, group in groupby(page, key=lambda row: row.artist_id):
                    if tracks and current != artist_id:
                        yield tracks
                        tracks = []
                    artist_id = current
                    tracks += map(_record, group)
            if tracks:
                yield tracks
        finally:
            await rows.close()

    async def assign(self, assignments: Sequence[TrackAssignment]) -> None:
        await copy_records(
            self._session,
            "track_stage_placed",
            ("cluster", "source", "source_key", "method", "isrc"),
            (
                (
                    placed.cluster,
                    placed.key.source.value,
                    placed.key.key,
                    (placed.method or MatchMethod.origin).value,
                    placed.isrc,
                )
                for placed in assignments
            ),
        )

    async def contested_ids(self) -> Sequence[TrackClaim]:
        await self._run((_COLLECT_PLACED, "ANALYZE track_stage_clusters", *_CLAIMS))
        rows = await self._session.execute(text(_CONTESTED))
        return [
            TrackClaim(cluster, SourceKey(CatalogSource(source), key), previous_id)
            for cluster, source, key, previous_id in rows
        ]

    async def write(self, ids: Mapping[int, int], *, reuse_search: bool) -> dict[str, int]:
        with log_duration(log, "describe tracks"):
            await copy_records(
                self._session, "track_stage_ids", ("cluster", "track_id"), list(ids.items())
            )
            await self._run((_NEW_IDS, "ANALYZE track_stage_ids"))
            for model in _TABLES:
                await self._writer.create_next(model)
            await self._run(_FILL, reuse_search=reuse_search)
        with log_duration(log, "write tracks"):
            owner = await self._writer.owns(CatalogTrackRow)
            if owner:
                await self._run((_LONG_PENDING_LIST,))
            written = {
                model: await self._writer.upsert(model, kept=("search",)) for model in _TABLES
            }
            deleted = {
                model: await self._writer.delete_missing(model) for model in reversed(_TABLES)
            }
            await self._writer.finish(written, deleted)
            if owner:
                await self._run((_MERGE_PENDING,))
        return await self.count()

    async def count(self) -> dict[str, int]:
        counters = (await self._session.execute(text(_COUNTERS))).mappings().one()
        return {name: int(count) for name, count in counters.items()}


def _earlier(first: datetime | None, second: datetime | None) -> datetime | None:
    return min(filter(None, (first, second)), default=None)


def _record(row: Any) -> TrackRecord:  # noqa: ANN401
    return TrackRecord.of(
        SourceKey(CatalogSource(row.source), row.source_key),
        row.title,
        row.artist,
        duration_ms=row.duration_ms,
        isrc=row.isrc,
        explicit=bool(row.explicit),
    )
