"""Mark Bandcamp releases matched only as features or remixes.

Revision ID: ab1200000017
Revises: ab1200000016
Create Date: 2026-12-23

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "ab1200000017"
down_revision: str | Sequence[str] | None = "ab1200000016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "releases",
        sa.Column("is_feature", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        schema="bandcamp",
    )


def downgrade() -> None:
    op.drop_column("releases", "is_feature", schema="bandcamp")
