"""Distinguish stored responses by provider."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "ab1200000003"
down_revision = "ab1200000002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "raw_payloads",
        sa.Column(
            "source",
            postgresql.ENUM(name="data_source", create_type=False),
            nullable=False,
            server_default=sa.text("'spotify'::data_source"),
        ),
    )
    op.drop_constraint("pk_raw_payloads", "raw_payloads", type_="primary")
    op.create_primary_key(
        "pk_raw_payloads", "raw_payloads", ["entity_type", "entity_id", "source", "endpoint"]
    )


def downgrade() -> None:
    op.drop_constraint("pk_raw_payloads", "raw_payloads", type_="primary")
    op.create_primary_key(
        "pk_raw_payloads", "raw_payloads", ["entity_type", "entity_id", "endpoint"]
    )
    op.drop_column("raw_payloads", "source")
