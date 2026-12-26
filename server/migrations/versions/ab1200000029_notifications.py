"""ops.notifications: the outbox of the messages to the user

Revision ID: ab1200000029
Revises: ab1200000028
Create Date: 2026-12-26

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "ab1200000029"
down_revision: str | Sequence[str] | None = "ab1200000028"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TIME = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "notifications",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("event_key", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("silent", sa.Boolean(), nullable=False),
        sa.Column("created_at", TIME, nullable=False),
        sa.Column("expires_at", TIME, nullable=False),
        sa.Column("next_attempt_at", TIME, nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("sent_at", TIME),
        sa.Column("dropped_at", TIME),
        sa.Column("error", sa.Text()),
        sa.Column("error_at", TIME),
        sa.CheckConstraint(
            "kind IN ('job_failed', 'job_finished', 'login_lost', 'build_failed', "
            "'reparse_failed', 'test')",
            name=op.f("ck_notifications_kind"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notifications")),
        sa.UniqueConstraint("event_key", name=op.f("uq_notifications_event_key")),
        schema="ops",
    )
    op.create_index(
        "ix_notifications_pending",
        "notifications",
        ["next_attempt_at"],
        schema="ops",
        postgresql_where=sa.text("sent_at IS NULL AND dropped_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_table("notifications", schema="ops")
