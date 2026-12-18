"""Stable pagination key for raw payload replay."""
from alembic import op
import sqlalchemy as sa
revision = "ab1200000002"
down_revision = "ab1200000001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("raw_payloads", sa.Column("row_id", sa.BigInteger(), sa.Identity(), nullable=False))
    op.create_unique_constraint("uq_raw_payloads_row_id", "raw_payloads", ["row_id"])
    op.create_index("ix_raw_payloads_fetched_at_row_id", "raw_payloads", ["fetched_at", "row_id"])


def downgrade() -> None:
    op.drop_index("ix_raw_payloads_fetched_at_row_id", table_name="raw_payloads")
    op.drop_constraint("uq_raw_payloads_row_id", "raw_payloads", type_="unique")
    op.drop_column("raw_payloads", "row_id")
