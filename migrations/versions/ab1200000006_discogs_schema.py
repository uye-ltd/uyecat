"""create the discogs schema

Revision ID: ab1200000006
Revises: ab1200000005
Create Date: 2026-12-18

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "ab1200000006"
down_revision: str | Sequence[str] | None = "ab1200000005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "discogs"
FETCHED = "is_stub OR fetched_at IS NOT NULL"


def _ts(name: str, **kwargs: object) -> sa.Column[object]:
    return sa.Column(name, sa.DateTime(timezone=True), **kwargs)  # type: ignore[arg-type]


def _stub_columns() -> list[sa.Column[object]]:
    return [
        sa.Column("is_stub", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        _ts("fetched_at", nullable=True),
    ]


def _text(name: str, default: str = "") -> sa.Column[object]:
    return sa.Column(name, sa.Text(), server_default=default, nullable=False)


def upgrade() -> None:
    op.execute(f"CREATE SCHEMA {SCHEMA}")

    op.create_table(
        "artists",
        sa.Column("id", sa.BigInteger(), autoincrement=False, nullable=False),
        _text("name"),
        _text("real_name"),
        _text("profile"),
        _text("data_quality"),
        *_stub_columns(),
        sa.CheckConstraint(FETCHED, name=op.f("ck_artists_fetched")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_artists")),
        schema=SCHEMA,
    )
    op.create_table(
        "labels",
        sa.Column("id", sa.BigInteger(), autoincrement=False, nullable=False),
        _text("name"),
        _text("profile"),
        _text("contact_info"),
        _text("data_quality"),
        sa.Column("parent_label_id", sa.BigInteger(), nullable=True),
        *_stub_columns(),
        sa.CheckConstraint(FETCHED, name=op.f("ck_labels_fetched")),
        sa.ForeignKeyConstraint(
            ["parent_label_id"],
            ["discogs.labels.id"],
            name=op.f("fk_labels_parent_label_id_labels"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_labels")),
        schema=SCHEMA,
    )
    op.create_index("ix_labels_parent_label_id", "labels", ["parent_label_id"], schema=SCHEMA)
    op.create_table(
        "masters",
        sa.Column("id", sa.BigInteger(), autoincrement=False, nullable=False),
        _text("title"),
        sa.Column("year", sa.SmallInteger(), nullable=True),
        sa.Column("main_release_id", sa.BigInteger(), nullable=True),
        _text("data_quality"),
        *_stub_columns(),
        sa.CheckConstraint(FETCHED, name=op.f("ck_masters_fetched")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_masters")),
        schema=SCHEMA,
    )
    op.create_table(
        "releases",
        sa.Column("id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("master_id", sa.BigInteger(), nullable=True),
        _text("title"),
        _text("country"),
        _text("released"),
        sa.Column("year", sa.SmallInteger(), nullable=True),
        _text("status"),
        _text("data_quality"),
        *_stub_columns(),
        sa.CheckConstraint(FETCHED, name=op.f("ck_releases_fetched")),
        sa.ForeignKeyConstraint(
            ["master_id"],
            ["discogs.masters.id"],
            name=op.f("fk_releases_master_id_masters"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_releases")),
        schema=SCHEMA,
    )
    op.create_index("ix_releases_master_id", "releases", ["master_id"], schema=SCHEMA)

    def release_fk(table: str) -> sa.ForeignKeyConstraint:
        return sa.ForeignKeyConstraint(
            ["release_id"],
            ["discogs.releases.id"],
            name=op.f(f"fk_{table}_release_id_releases"),
            ondelete="CASCADE",
        )

    op.create_table(
        "release_artists",
        sa.Column("release_id", sa.BigInteger(), nullable=False),
        sa.Column("position", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("artist_id", sa.BigInteger(), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        _text("anv"),
        _text("join"),
        _text("role"),
        _text("tracks"),
        sa.Column("is_extra", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.ForeignKeyConstraint(
            ["artist_id"],
            ["discogs.artists.id"],
            name=op.f("fk_release_artists_artist_id_artists"),
            ondelete="SET NULL",
        ),
        release_fk("release_artists"),
        sa.PrimaryKeyConstraint("release_id", "position", name=op.f("pk_release_artists")),
        schema=SCHEMA,
    )
    op.create_index("ix_release_artists_artist_id", "release_artists", ["artist_id"], schema=SCHEMA)
    op.create_table(
        "release_labels",
        sa.Column("release_id", sa.BigInteger(), nullable=False),
        sa.Column("position", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("label_id", sa.BigInteger(), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        _text("catno"),
        sa.ForeignKeyConstraint(
            ["label_id"],
            ["discogs.labels.id"],
            name=op.f("fk_release_labels_label_id_labels"),
            ondelete="SET NULL",
        ),
        release_fk("release_labels"),
        sa.PrimaryKeyConstraint("release_id", "position", name=op.f("pk_release_labels")),
        schema=SCHEMA,
    )
    op.create_index("ix_release_labels_label_id", "release_labels", ["label_id"], schema=SCHEMA)
    op.create_table(
        "release_formats",
        sa.Column("release_id", sa.BigInteger(), nullable=False),
        sa.Column("position", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("qty", sa.Integer(), nullable=True),
        _text("text"),
        sa.Column(
            "descriptions", postgresql.ARRAY(sa.Text()), server_default="{}", nullable=False
        ),
        release_fk("release_formats"),
        sa.PrimaryKeyConstraint("release_id", "position", name=op.f("pk_release_formats")),
        schema=SCHEMA,
    )
    op.create_table(
        "release_identifiers",
        sa.Column("release_id", sa.BigInteger(), nullable=False),
        sa.Column("position", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("type", sa.Text(), nullable=False),
        _text("value"),
        _text("description"),
        sa.Column("barcode_normalized", sa.Text(), nullable=True),
        release_fk("release_identifiers"),
        sa.PrimaryKeyConstraint("release_id", "position", name=op.f("pk_release_identifiers")),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_release_identifiers_barcode_normalized",
        "release_identifiers",
        ["barcode_normalized"],
        schema=SCHEMA,
        postgresql_where=sa.text("barcode_normalized IS NOT NULL"),
    )
    op.create_table(
        "release_tracks",
        sa.Column("release_id", sa.BigInteger(), nullable=False),
        sa.Column("sequence", sa.Integer(), autoincrement=False, nullable=False),
        _text("position"),
        _text("type", "track"),
        _text("title"),
        _text("duration"),
        sa.Column("duration_seconds", sa.Integer(), nullable=True),
        release_fk("release_tracks"),
        sa.PrimaryKeyConstraint("release_id", "sequence", name=op.f("pk_release_tracks")),
        schema=SCHEMA,
    )
    op.create_table(
        "raw_payloads",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("entity_type", sa.Text(), nullable=False),
        sa.Column("entity_id", sa.BigInteger(), nullable=False),
        sa.Column("endpoint", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        _ts("fetched_at", nullable=False),
        sa.CheckConstraint(
            "entity_type IN ('artist', 'label', 'master', 'release')",
            name=op.f("ck_raw_payloads_entity_type"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_raw_payloads")),
        sa.UniqueConstraint(
            "entity_type", "entity_id", "endpoint", name=op.f("uq_raw_payloads_entity")
        ),
        schema=SCHEMA,
    )
    op.create_table(
        "sync_state",
        sa.Column("target_type", sa.Text(), nullable=False),
        sa.Column("target_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("next_page", sa.Integer(), server_default="1", nullable=False),
        sa.Column("total_pages", sa.Integer(), nullable=True),
        _ts("started_at", server_default=sa.func.now(), nullable=False),
        _ts("completed_at", nullable=True),
        _ts("updated_at", server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "target_type IN ('artist', 'label')", name=op.f("ck_sync_state_target_type")
        ),
        sa.PrimaryKeyConstraint("target_type", "target_id", name=op.f("pk_sync_state")),
        schema=SCHEMA,
    )
    op.create_table(
        "release_listings",
        sa.Column("target_type", sa.Text(), nullable=False),
        sa.Column("target_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("release_id", sa.BigInteger(), nullable=False),
        _text("role"),
        sa.CheckConstraint(
            "target_type IN ('artist', 'label')", name=op.f("ck_release_listings_target_type")
        ),
        release_fk("release_listings"),
        sa.PrimaryKeyConstraint(
            "target_type", "target_id", "release_id", name=op.f("pk_release_listings")
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_release_listings_release_id", "release_listings", ["release_id"], schema=SCHEMA
    )


def downgrade() -> None:
    for table in (
        "release_listings",
        "sync_state",
        "raw_payloads",
        "release_tracks",
        "release_identifiers",
        "release_formats",
        "release_labels",
        "release_artists",
        "releases",
        "masters",
        "labels",
        "artists",
    ):
        op.drop_table(table, schema=SCHEMA)
    op.execute(f"DROP SCHEMA {SCHEMA}")
