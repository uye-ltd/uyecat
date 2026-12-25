"""create the bandcamp schema

Revision ID: ab1200000008
Revises: ab1200000007
Create Date: 2026-12-18

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "ab1200000008"
down_revision: str | Sequence[str] | None = "ab1200000007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "bandcamp"
FETCHED = "is_stub OR fetched_at IS NOT NULL"


def _ts(name: str, **kwargs: object) -> sa.Column[object]:
    return sa.Column(name, sa.DateTime(timezone=True), **kwargs)  # type: ignore[arg-type]


def _text(name: str) -> sa.Column[object]:
    return sa.Column(name, sa.Text(), server_default="", nullable=False)


def _release_fk(table: str, column: str = "release_id") -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["item_type", column],
        ["bandcamp.releases.item_type", "bandcamp.releases.id"],
        name=op.f(f"fk_{table}_item_type_releases"),
        ondelete="CASCADE",
    )


def _account_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["account_id"],
        ["bandcamp.accounts.id"],
        name=op.f(f"fk_{table}_account_id_accounts"),
        ondelete="CASCADE",
    )


def _item_type() -> sa.Column[object]:
    return sa.Column("item_type", sa.Text(), nullable=False)


def upgrade() -> None:
    op.execute(f"CREATE SCHEMA {SCHEMA}")

    op.create_table(
        "accounts",
        sa.Column("id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("is_label", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        _text("host"),
        _text("name"),
        _text("location"),
        sa.Column("is_stub", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        _ts("fetched_at", nullable=True),
        sa.CheckConstraint(FETCHED, name=op.f("ck_accounts_fetched")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounts")),
        schema=SCHEMA,
    )
    op.create_index("ix_accounts_host", "accounts", ["host"], schema=SCHEMA)

    op.create_table(
        "releases",
        _item_type(),
        sa.Column("id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("account_id", sa.BigInteger(), nullable=False),
        _text("title"),
        _text("artist"),
        sa.Column("release_date", sa.Date(), nullable=True),
        _text("upc"),
        sa.Column("upc_normalized", sa.Text(), nullable=True),
        _text("label"),
        sa.Column("art_id", sa.BigInteger(), nullable=True),
        _text("url"),
        sa.Column("is_stub", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        _ts("fetched_at", nullable=True),
        _ts("gone_at", nullable=True),
        sa.CheckConstraint(FETCHED, name=op.f("ck_releases_fetched")),
        sa.CheckConstraint(
            "item_type IN ('album', 'track')", name=op.f("ck_releases_item_type")
        ),
        _account_fk("releases"),
        sa.PrimaryKeyConstraint("item_type", "id", name=op.f("pk_releases")),
        schema=SCHEMA,
    )
    op.create_index("ix_releases_account_id", "releases", ["account_id"], schema=SCHEMA)
    op.create_index(
        "ix_releases_upc_normalized",
        "releases",
        ["upc_normalized"],
        schema=SCHEMA,
        postgresql_where=sa.text("upc_normalized IS NOT NULL"),
    )

    op.create_table(
        "tracks",
        _item_type(),
        sa.Column("release_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("sequence", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("track_id", sa.BigInteger(), nullable=True),
        sa.Column("number", sa.Integer(), nullable=True),
        _text("title"),
        _text("artist"),
        _text("isrc"),
        sa.Column("duration_seconds", sa.Integer(), nullable=True),
        _release_fk("tracks"),
        sa.PrimaryKeyConstraint("item_type", "release_id", "sequence", name=op.f("pk_tracks")),
        schema=SCHEMA,
    )
    op.create_index("ix_tracks_track_id", "tracks", ["track_id"], schema=SCHEMA)
    op.create_index(
        "ix_tracks_isrc",
        "tracks",
        ["isrc"],
        schema=SCHEMA,
        postgresql_where=sa.text("isrc <> ''"),
    )

    op.create_table(
        "release_tags",
        _item_type(),
        sa.Column("release_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("position", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("tag", sa.Text(), nullable=False),
        _release_fk("release_tags"),
        sa.PrimaryKeyConstraint(
            "item_type", "release_id", "position", name=op.f("pk_release_tags")
        ),
        schema=SCHEMA,
    )
    op.create_index("ix_release_tags_tag", "release_tags", ["tag"], schema=SCHEMA)

    op.create_table(
        "account_listings",
        sa.Column("account_id", sa.BigInteger(), nullable=False),
        _item_type(),
        sa.Column("release_id", sa.BigInteger(), autoincrement=False, nullable=False),
        _account_fk("account_listings"),
        _release_fk("account_listings"),
        sa.PrimaryKeyConstraint(
            "account_id", "item_type", "release_id", name=op.f("pk_account_listings")
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_account_listings_release",
        "account_listings",
        ["item_type", "release_id"],
        schema=SCHEMA,
    )

    op.create_table(
        "raw_payloads",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("entity_type", sa.Text(), nullable=False),
        sa.Column("entity_id", sa.BigInteger(), nullable=False),
        _text("url"),
        _text("content_type"),
        sa.Column("body", sa.Text(), nullable=False),
        _ts("fetched_at", nullable=False),
        sa.CheckConstraint(
            "entity_type IN ('account', 'album', 'track')",
            name=op.f("ck_raw_payloads_entity_type"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_raw_payloads")),
        sa.UniqueConstraint("entity_type", "entity_id", name=op.f("uq_raw_payloads_entity")),
        schema=SCHEMA,
    )

    op.create_table(
        "sync_state",
        sa.Column("account_id", sa.BigInteger(), nullable=False),
        sa.Column("next_page", sa.Integer(), server_default="1", nullable=False),
        sa.Column("total_pages", sa.Integer(), nullable=True),
        _ts("started_at", server_default=sa.func.now(), nullable=False),
        _ts("completed_at", nullable=True),
        _ts("updated_at", server_default=sa.func.now(), nullable=False),
        _ts("refetch_before", nullable=True),
        _account_fk("sync_state"),
        sa.PrimaryKeyConstraint("account_id", name=op.f("pk_sync_state")),
        schema=SCHEMA,
    )


def downgrade() -> None:
    for table in (
        "sync_state",
        "raw_payloads",
        "account_listings",
        "release_tags",
        "tracks",
        "releases",
        "accounts",
    ):
        op.drop_table(table, schema=SCHEMA)
    op.execute(f"DROP SCHEMA {SCHEMA}")
