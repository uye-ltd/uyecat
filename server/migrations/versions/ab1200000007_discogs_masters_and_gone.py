"""track master versions, gone entities and forced refetches for discogs

Revision ID: ab1200000007
Revises: ab1200000006
Create Date: 2026-12-18

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "ab1200000007"
down_revision: str | Sequence[str] | None = "ab1200000006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "discogs"


def _ts(name: str) -> sa.Column[object]:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=True)


def upgrade() -> None:
    op.add_column(
        "masters",
        sa.Column("versions_next_page", sa.Integer(), server_default="1", nullable=False),
        schema=SCHEMA,
    )
    op.add_column("masters", _ts("versions_completed_at"), schema=SCHEMA)
    op.add_column("masters", _ts("gone_at"), schema=SCHEMA)
    op.add_column("releases", _ts("gone_at"), schema=SCHEMA)
    op.add_column("sync_state", _ts("refetch_before"), schema=SCHEMA)
    op.create_table(
        "master_listings",
        sa.Column("target_type", sa.Text(), nullable=False),
        sa.Column("target_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("master_id", sa.BigInteger(), nullable=False),
        sa.Column("role", sa.Text(), server_default="", nullable=False),
        sa.CheckConstraint(
            "target_type IN ('artist', 'label')", name=op.f("ck_master_listings_target_type")
        ),
        sa.ForeignKeyConstraint(
            ["master_id"],
            ["discogs.masters.id"],
            name=op.f("fk_master_listings_master_id_masters"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "target_type", "target_id", "master_id", name=op.f("pk_master_listings")
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_master_listings_master_id", "master_listings", ["master_id"], schema=SCHEMA
    )


def downgrade() -> None:
    op.drop_table("master_listings", schema=SCHEMA)
    op.drop_column("sync_state", "refetch_before", schema=SCHEMA)
    op.drop_column("releases", "gone_at", schema=SCHEMA)
    op.drop_column("masters", "gone_at", schema=SCHEMA)
    op.drop_column("masters", "versions_completed_at", schema=SCHEMA)
    op.drop_column("masters", "versions_next_page", schema=SCHEMA)
