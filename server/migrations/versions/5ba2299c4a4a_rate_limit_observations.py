"""rate limit observations

Revision ID: 5ba2299c4a4a
Revises: 12d326565947
Create Date: 2026-09-21 03:57:17.433540

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "5ba2299c4a4a"
down_revision: str | Sequence[str] | None = "12d326565947"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "rate_limits",
        sa.Column("endpoint_group", sa.Text(), nullable=False),
        sa.Column("endpoint", sa.Text(), nullable=False),
        sa.Column("resets_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("endpoint_group", name=op.f("pk_rate_limits")),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("rate_limits")
