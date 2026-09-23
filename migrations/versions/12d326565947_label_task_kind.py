"""label task kind

Revision ID: 12d326565947
Revises: f0f92948210c
Create Date: 2026-09-20 05:58:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "12d326565947"
down_revision: str | Sequence[str] | None = "f0f92948210c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema.

    ``ALTER TYPE ... ADD VALUE`` cannot run inside a transaction block.
    """
    connection = op.get_bind()
    connection.execute(sa.text("COMMIT"))
    connection.execute(sa.text("ALTER TYPE task_kind ADD VALUE IF NOT EXISTS 'label'"))
    connection.execute(sa.text("BEGIN"))


def downgrade() -> None:
    """Downgrade schema.

    The value stays: PostgreSQL cannot drop one, and a wider enum is harmless.
    """
