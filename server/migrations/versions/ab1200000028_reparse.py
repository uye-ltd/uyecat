"""ops.reparse: who asked for stored responses to be parsed again, and how it goes

Revision ID: ab1200000028
Revises: ab1200000027
Create Date: 2026-12-26

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "ab1200000028"
down_revision: str | Sequence[str] | None = "ab1200000027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TIME = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "reparse",
        sa.Column("id", sa.SmallInteger(), autoincrement=False, nullable=False),
        sa.Column("requested_at", TIME),
        sa.Column("lease_owner", sa.Text()),
        sa.Column("heartbeat_at", TIME),
        sa.Column("started_at", TIME),
        sa.Column("finished_at", TIME),
        sa.Column("error", sa.Text()),
        sa.Column("done", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("total", sa.Integer()),
        sa.CheckConstraint("id = 1", name=op.f("ck_reparse_single_row")),
        sa.CheckConstraint(
            "(lease_owner IS NULL) = (heartbeat_at IS NULL)", name=op.f("ck_reparse_lease")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_reparse")),
        schema="ops",
    )


def downgrade() -> None:
    op.drop_table("reparse", schema="ops")
