"""playlist item snapshots and deepen task kind

Revision ID: f0f92948210c
Revises: dd5935ca3128
Create Date: 2026-09-20 05:46:36.469956

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f0f92948210c"
down_revision: str | Sequence[str] | None = "dd5935ca3128"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _add_enum_value() -> None:
    """``ALTER TYPE ... ADD VALUE`` cannot run inside a transaction block."""
    connection = op.get_bind()
    connection.execute(sa.text("COMMIT"))
    connection.execute(sa.text("ALTER TYPE task_kind ADD VALUE IF NOT EXISTS 'deepen'"))
    connection.execute(sa.text("BEGIN"))


def _backfill_item_snapshots() -> None:
    """A playlist with stored items was stored from the snapshot recorded beside it.

    The rows predate the distinction, so the only honest source is the snapshot the
    playlist already carries. Playlists with no items keep a NULL marker and are re-read.
    """
    op.execute(
        """
        UPDATE playlists p
        SET items_snapshot_id = p.snapshot_id,
            items_fetched_at = p.fetched_at
        WHERE p.snapshot_id IS NOT NULL
          AND EXISTS (SELECT 1 FROM playlist_tracks t WHERE t.playlist_id = p.id)
        """
    )


def upgrade() -> None:
    """Upgrade schema."""
    _add_enum_value()
    op.add_column("playlists", sa.Column("items_snapshot_id", sa.Text(), nullable=True))
    op.add_column(
        "playlists", sa.Column("items_fetched_at", sa.DateTime(timezone=True), nullable=True)
    )
    _backfill_item_snapshots()


def downgrade() -> None:
    """Downgrade schema.

    The enum value stays: PostgreSQL cannot drop one, and a wider enum is harmless.
    """
    op.drop_column("playlists", "items_fetched_at")
    op.drop_column("playlists", "items_snapshot_id")
