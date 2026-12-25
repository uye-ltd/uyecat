"""Track completed catalog profiles and current-attempt counters."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
revision = "ab1200000001"
down_revision = "9c73a4b1d2e6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tasks", sa.Column("attempt_counters", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")))
    op.create_table("catalog_completions",
        sa.Column("artist_id", sa.BigInteger(), sa.ForeignKey("artists.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("source", postgresql.ENUM(name="data_source", create_type=False), primary_key=True),
        sa.Column("profile", sa.Text(), primary_key=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=False))


def downgrade() -> None:
    op.drop_table("catalog_completions")
    op.drop_column("tasks", "attempt_counters")
