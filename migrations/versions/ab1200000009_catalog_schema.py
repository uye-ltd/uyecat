"""create the catalog schema

Revision ID: ab1200000009
Revises: ab1200000008
Create Date: 2026-12-18

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "ab1200000009"
down_revision: str | Sequence[str] | None = "ab1200000008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "catalog"
SOURCES = "IN ('spotify', 'discogs', 'bandcamp')"


def _id() -> sa.Column[object]:
    return sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False)


def _text(name: str, **kwargs: object) -> sa.Column[object]:
    kwargs.setdefault("nullable", False)
    return sa.Column(name, sa.Text(), **kwargs)  # type: ignore[arg-type]


def _texts(name: str) -> sa.Column[object]:
    return sa.Column(name, postgresql.ARRAY(sa.Text()), server_default="{}", nullable=False)


def _ref(table: str, column: str, target: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column],
        [f"{SCHEMA}.{target}.id"],
        name=op.f(f"fk_{table}_{column}_{target}"),
        ondelete="CASCADE",
    )


def _check(table: str, name: str, condition: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(condition, name=op.f(f"ck_{table}_{name}"))


def _create_links(table: str, column: str, target: str) -> None:
    op.create_table(
        table,
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        _text("source"),
        _text("source_key"),
        sa.Column(column, sa.BigInteger(), nullable=False),
        _text("method"),
        sa.Column("confidence", sa.REAL(), nullable=False),
        _text("status"),
        _text("matched_source", nullable=True),
        _text("matched_key", nullable=True),
        _check(table, "source", f"source {SOURCES}"),
        _check(table, "status", "status IN ('auto', 'pending', 'confirmed')"),
        _check(table, "confidence", "confidence BETWEEN 0 AND 1"),
        _check(
            table,
            "matched",
            "(matched_source IS NULL) = (matched_key IS NULL)"
            " AND (status = 'auto' OR matched_key IS NOT NULL)",
        ),
        _ref(table, column, target),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
        schema=SCHEMA,
    )
    op.create_index(
        f"uq_{table}_source_key",
        table,
        ["source", "source_key"],
        unique=True,
        schema=SCHEMA,
        postgresql_where=sa.text("status <> 'pending'"),
    )
    op.create_index(
        f"uq_{table}_pending",
        table,
        ["source", "source_key", "matched_source", "matched_key"],
        unique=True,
        schema=SCHEMA,
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_index(f"ix_{table}_{column}", table, [column], schema=SCHEMA)


def upgrade() -> None:
    op.execute(f"CREATE SCHEMA {SCHEMA}")

    for table in ("artists", "labels"):
        op.create_table(
            table,
            _id(),
            _text("name"),
            _check(table, "name", "name <> ''"),
            sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
            schema=SCHEMA,
        )

    op.create_table(
        "release_groups",
        _id(),
        _text("title"),
        _text("type"),
        sa.Column("year", sa.SmallInteger(), nullable=True),
        _check("release_groups", "title", "title <> ''"),
        _check(
            "release_groups",
            "type",
            "type IN ('album', 'ep', 'single', 'compilation', 'unknown')",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_release_groups")),
        schema=SCHEMA,
    )

    op.create_table(
        "releases",
        _id(),
        sa.Column("group_id", sa.BigInteger(), nullable=False),
        _text("title"),
        sa.Column("year", sa.SmallInteger(), nullable=True),
        _text("released", nullable=True),
        _text("barcode", nullable=True),
        _text("country", nullable=True),
        _texts("formats"),
        sa.Column("popularity", sa.SmallInteger(), nullable=True),
        _text("cover_url", nullable=True),
        _text("buy_url", nullable=True),
        _texts("tags"),
        _check("releases", "title", "title <> ''"),
        _ref("releases", "group_id", "release_groups"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_releases")),
        schema=SCHEMA,
    )
    op.create_index("ix_releases_group_id", "releases", ["group_id"], schema=SCHEMA)

    op.create_table(
        "group_artists",
        sa.Column("group_id", sa.BigInteger(), nullable=False),
        sa.Column("position", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("artist_id", sa.BigInteger(), nullable=True),
        _text("name"),
        _text("role"),
        _check("group_artists", "role", "role IN ('main', 'appearance')"),
        _ref("group_artists", "group_id", "release_groups"),
        _ref("group_artists", "artist_id", "artists"),
        sa.PrimaryKeyConstraint("group_id", "position", name=op.f("pk_group_artists")),
        sa.UniqueConstraint("group_id", "artist_id", name=op.f("uq_group_artists_artist")),
        schema=SCHEMA,
    )
    op.create_index("ix_group_artists_artist_id", "group_artists", ["artist_id"], schema=SCHEMA)

    op.create_table(
        "release_labels",
        sa.Column("release_id", sa.BigInteger(), nullable=False),
        sa.Column("position", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("label_id", sa.BigInteger(), nullable=False),
        _text("catno", server_default=""),
        _text("source"),
        _check("release_labels", "source", f"source {SOURCES}"),
        _ref("release_labels", "release_id", "releases"),
        _ref("release_labels", "label_id", "labels"),
        sa.PrimaryKeyConstraint("release_id", "position", name=op.f("pk_release_labels")),
        schema=SCHEMA,
    )
    op.create_index("ix_release_labels_label_id", "release_labels", ["label_id"], schema=SCHEMA)

    _create_links("artist_links", "artist_id", "artists")
    _create_links("label_links", "label_id", "labels")
    _create_links("group_links", "group_id", "release_groups")
    _create_links("release_links", "release_id", "releases")

    op.create_table(
        "match_decisions",
        _text("entity_type"),
        _text("left_source"),
        _text("left_key"),
        _text("right_source"),
        _text("right_key"),
        _text("decision"),
        _text("note", server_default=""),
        sa.Column(
            "decided_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        _check(
            "match_decisions",
            "entity_type",
            "entity_type IN ('artist', 'label', 'group', 'release')",
        ),
        _check("match_decisions", "decision", "decision IN ('confirm', 'reject')"),
        _check("match_decisions", "sources", f"left_source {SOURCES} AND right_source {SOURCES}"),
        _check(
            "match_decisions",
            "ordered",
            'left_source COLLATE "C" < right_source COLLATE "C" OR ('
            'left_source = right_source AND left_key COLLATE "C" < right_key COLLATE "C")',
        ),
        sa.PrimaryKeyConstraint(
            "entity_type",
            "left_source",
            "left_key",
            "right_source",
            "right_key",
            name=op.f("pk_match_decisions"),
        ),
        schema=SCHEMA,
    )


def downgrade() -> None:
    """Drop the schema. This includes ``match_decisions``, the only table not rebuildable."""
    for table in (
        "match_decisions",
        "release_links",
        "group_links",
        "label_links",
        "artist_links",
        "release_labels",
        "group_artists",
        "releases",
        "release_groups",
        "labels",
        "artists",
    ):
        op.drop_table(table, schema=SCHEMA)
    op.execute(f"DROP SCHEMA {SCHEMA}")
