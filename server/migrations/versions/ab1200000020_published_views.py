"""add the views and the query function other projects read

A contract: columns are only ever added, and readers name the columns they select. The views may
read nothing but the ``track*`` tables of the catalog, since those alone are free of Discogs data,
which must not be displayed. They run with the rights of their owner, so a reader needs none on
``catalog``. See ``docs/published.md``.

Revision ID: ab1200000020
Revises: ab1200000019
Create Date: 2026-12-25

"""

from collections.abc import Sequence

from alembic import op

revision: str = "ab1200000020"
down_revision: str | Sequence[str] | None = "ab1200000019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VIEWS = {
    "tracks": (
        """
        SELECT t.id AS track_id, t.source, t.source_key, t.title, t.artists, t.duration_ms,
               t.isrc, t.explicit, t.year, t.release_source, t.release_key,
               r.title AS release_title, r.label, r.cover_url, t.tags, t.label_keys, t.search
        FROM catalog.tracks t
        LEFT JOIN catalog.track_releases r
               ON r.source = t.release_source AND r.source_key = t.release_key
        """,
        "One row per recording, whatever the number of source tracks and releases. track_id can"
        " retire: store source and source_key, and resolve them through track_keys. Search with"
        " search @@ published.search_query(text).",
    ),
    "releases": (
        """
        SELECT source, source_key, group_id, is_main, title, artists, type, released, year, label,
               label_key, cover_url, url, track_count, total_tracks, duration_ms, tags, search
        FROM catalog.track_releases
        """,
        "One row per Spotify album or Bandcamp release. group_id joins the copies of one album"
        " and is_main marks one of them. It is incomplete when track_count < total_tracks.",
    ),
    "release_tracks": (
        """
        SELECT source, release_key, position, disc_number, track_number, track_key, track_id
        FROM catalog.track_release_items
        """,
        "The tracks of a release in order. release_key is releases.source_key. One track_id may"
        " be on a release twice.",
    ),
    "track_keys": (
        "SELECT source, source_key, track_id FROM catalog.track_links",
        "The present track_id of every source track, not only of those tracks shows.",
    ),
    "facets": (
        "SELECT kind, key, name, tracks FROM catalog.track_facets",
        "Tags (kind tag, the values of tags) and labels (kind label, the values of label_keys)"
        " with the number of recordings that have them.",
    ),
}


def upgrade() -> None:
    for name, (query, comment) in VIEWS.items():
        op.execute(f"CREATE VIEW published.{name} AS {query}")
        op.execute(f"COMMENT ON VIEW published.{name} IS '{comment}'")
    # The words go through the same parser as the indexed text, so both are cut alike. Lexemes
    # are letters and digits only, so nothing a user types can break the query.
    op.execute(r"""
        CREATE FUNCTION published.search_query(value text) RETURNS tsquery
        LANGUAGE sql IMMUTABLE PARALLEL SAFE
        RETURN (
            SELECT coalesce(string_agg(quote_literal(lexeme) || '\:*', ' & '), '')\:\:tsquery
            FROM unnest(to_tsvector('simple', published.search_words(value)))
        )
        """)
    op.execute(
        "COMMENT ON FUNCTION published.search_query(text) IS 'Every word of what a user typed,"
        " each as the beginning of a word. Text without letters and digits gives an empty query,"
        " which matches nothing.'"
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION published.search_query(text)")
    for name in reversed(VIEWS):
        op.execute(f"DROP VIEW published.{name}")
