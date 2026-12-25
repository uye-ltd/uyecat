"""add the consolidated tracks to the catalog

``published.fold`` and ``published.search_words`` come with them, because the build fills the
``search`` columns through them. The views and the query function that readers use follow in the
next revision.

The functions name the collation ``pg_c_utf8``, which is part of PostgreSQL 17 and later, so that
their result does not depend on the operating system and they may be called immutable. ``fold``
ends with NFC, because taking marks off leaves Japanese and Korean letters in parts.

Revision ID: ab1200000019
Revises: ab1200000018
Create Date: 2026-12-25

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "ab1200000019"
down_revision: str | Sequence[str] | None = "ab1200000018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SHOWN_SOURCES = "IN ('spotify', 'bandcamp')"


def _texts(name: str) -> sa.Column[list[str]]:
    return sa.Column(name, postgresql.ARRAY(sa.Text()), server_default="{}", nullable=False)


def upgrade() -> None:
    op.create_table(
        "tracks",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("source_key", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        _texts("artists"),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("isrc", sa.Text(), nullable=True),
        sa.Column("explicit", sa.Boolean(), nullable=True),
        sa.Column("year", sa.SmallInteger(), nullable=True),
        sa.Column("release_source", sa.Text(), nullable=True),
        sa.Column("release_key", sa.Text(), nullable=True),
        _texts("tags"),
        _texts("label_keys"),
        sa.Column("search", postgresql.TSVECTOR(), nullable=False),
        sa.CheckConstraint(f"source {SHOWN_SOURCES}", name=op.f("ck_tracks_source")),
        sa.CheckConstraint(
            f"release_source {SHOWN_SOURCES}", name=op.f("ck_tracks_release_source")
        ),
        sa.CheckConstraint(
            "(release_source IS NULL) = (release_key IS NULL)", name=op.f("ck_tracks_release")
        ),
        sa.CheckConstraint("title <> ''", name=op.f("ck_tracks_title")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tracks")),
        schema="catalog",
    )
    for column in ("search", "tags", "label_keys"):
        op.create_index(
            f"ix_tracks_{column}", "tracks", [column], schema="catalog", postgresql_using="gin"
        )
    for column in ("year", "duration_ms"):
        op.create_index(f"ix_tracks_{column}", "tracks", [column], schema="catalog")

    op.create_table(
        "track_links",
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("source_key", sa.Text(), nullable=False),
        sa.Column("track_id", sa.BigInteger(), nullable=False),
        sa.Column("method", sa.Text(), nullable=False),
        sa.CheckConstraint(f"source {SHOWN_SOURCES}", name=op.f("ck_track_links_source")),
        sa.CheckConstraint(
            "method IN ('origin', 'isrc', 'artist_title_duration')",
            name=op.f("ck_track_links_method"),
        ),
        sa.ForeignKeyConstraint(
            ["track_id"],
            ["catalog.tracks.id"],
            name=op.f("fk_track_links_track_id_tracks"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("source", "source_key", name=op.f("pk_track_links")),
        schema="catalog",
    )
    op.create_index("ix_track_links_track_id", "track_links", ["track_id"], schema="catalog")

    op.create_table(
        "track_releases",
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("source_key", sa.Text(), nullable=False),
        sa.Column("release_id", sa.BigInteger(), nullable=False),
        sa.Column("group_id", sa.BigInteger(), nullable=False),
        sa.Column("is_main", sa.Boolean(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        _texts("artists"),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("released", sa.Text(), nullable=True),
        sa.Column("year", sa.SmallInteger(), nullable=True),
        sa.Column("label", sa.Text(), nullable=True),
        sa.Column("label_key", sa.Text(), nullable=True),
        sa.Column("cover_url", sa.Text(), nullable=True),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column("track_count", sa.Integer(), nullable=False),
        sa.Column("total_tracks", sa.Integer(), nullable=True),
        sa.Column("duration_ms", sa.BigInteger(), nullable=True),
        _texts("tags"),
        sa.Column("search", postgresql.TSVECTOR(), nullable=False),
        sa.CheckConstraint(f"source {SHOWN_SOURCES}", name=op.f("ck_track_releases_source")),
        sa.CheckConstraint("title <> ''", name=op.f("ck_track_releases_title")),
        sa.CheckConstraint(
            "type IN ('album', 'ep', 'single', 'compilation', 'unknown')",
            name=op.f("ck_track_releases_type"),
        ),
        sa.CheckConstraint(
            "(label IS NULL) = (label_key IS NULL)", name=op.f("ck_track_releases_label")
        ),
        sa.PrimaryKeyConstraint("source", "source_key", name=op.f("pk_track_releases")),
        schema="catalog",
    )
    op.create_index(
        "ix_track_releases_search",
        "track_releases",
        ["search"],
        schema="catalog",
        postgresql_using="gin",
    )
    for column in ("group_id", "label_key", "year"):
        op.create_index(f"ix_track_releases_{column}", "track_releases", [column], schema="catalog")

    op.create_table(
        "track_release_items",
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("release_key", sa.Text(), nullable=False),
        sa.Column("position", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("disc_number", sa.Integer(), nullable=False),
        sa.Column("track_number", sa.Integer(), nullable=False),
        sa.Column("track_key", sa.Text(), nullable=False),
        sa.Column("track_id", sa.BigInteger(), nullable=False),
        sa.CheckConstraint(f"source {SHOWN_SOURCES}", name=op.f("ck_track_release_items_source")),
        sa.ForeignKeyConstraint(
            ["track_id"],
            ["catalog.tracks.id"],
            name=op.f("fk_track_release_items_track_id_tracks"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "source", "release_key", "position", name=op.f("pk_track_release_items")
        ),
        schema="catalog",
    )
    op.create_index(
        "ix_track_release_items_track_id", "track_release_items", ["track_id"], schema="catalog"
    )

    op.create_table(
        "track_facets",
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("tracks", sa.Integer(), nullable=False),
        sa.CheckConstraint("kind IN ('tag', 'label')", name=op.f("ck_track_facets_kind")),
        sa.PrimaryKeyConstraint("kind", "key", name=op.f("pk_track_facets")),
        schema="catalog",
    )

    op.execute("CREATE SCHEMA published")
    op.execute(r"""
        CREATE FUNCTION published.fold(value text) RETURNS text
        LANGUAGE sql IMMUTABLE PARALLEL SAFE
        RETURN normalize(
            regexp_replace(
                normalize(lower(normalize(value, NFKC) COLLATE pg_c_utf8), NFD),
                '[\u0300-\u036f]', '', 'g'
            ),
            NFC
        )
        """)
    op.execute("""
        COMMENT ON FUNCTION published.fold(text) IS
        'The form names are compared in: compatibility forms unified, lower case, marks such as accents removed. Tag keys have it.'
        """)
    # Without this step the parser would keep "AC/DC" or "T.Raumschmiere" as one word, a file or
    # a host name, and the second half could not be found.
    # The backslashes only keep SQLAlchemy from taking ":alnum" for a parameter.
    op.execute(r"""
        CREATE FUNCTION published.search_words(value text) RETURNS text
        LANGUAGE sql IMMUTABLE PARALLEL SAFE
        RETURN regexp_replace(
            published.fold(value) COLLATE pg_c_utf8, '[^[\:alnum\:]]+', ' ', 'g'
        )
        """)
    op.execute("""
        COMMENT ON FUNCTION published.search_words(text) IS
        'The folded words of a text, everything but letters and digits replaced by spaces. The search columns and published.search_query are both built from it.'
        """)


def downgrade() -> None:
    op.execute("DROP FUNCTION published.search_words(text)")
    op.execute("DROP FUNCTION published.fold(text)")
    op.execute("DROP SCHEMA published")
    for table in ("track_facets", "track_release_items", "track_releases", "track_links", "tracks"):
        op.drop_table(table, schema="catalog")
