"""ops.catalog_build: who asked for a catalog build, who builds and how it went

Revision ID: ab1200000024
Revises: ab1200000023
Create Date: 2026-12-26

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "ab1200000024"
down_revision: str | Sequence[str] | None = "ab1200000023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TIME = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "catalog_build",
        sa.Column("id", sa.SmallInteger(), autoincrement=False, nullable=False),
        sa.Column("requested_at", TIME, nullable=True),
        sa.Column("lease_owner", sa.Text(), nullable=True),
        sa.Column("heartbeat_at", TIME, nullable=True),
        sa.Column("started_at", TIME, nullable=True),
        sa.Column("finished_at", TIME, nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("failures", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.CheckConstraint("id = 1", name=op.f("ck_catalog_build_single_row")),
        sa.CheckConstraint(
            "(lease_owner IS NULL) = (heartbeat_at IS NULL)", name=op.f("ck_catalog_build_lease")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_catalog_build")),
        schema="ops",
    )


def downgrade() -> None:
    op.drop_table("catalog_build", schema="ops")
