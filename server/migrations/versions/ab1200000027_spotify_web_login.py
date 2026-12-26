"""what the web client shows of the Spotify login, and logins that are under way

Revision ID: ab1200000027
Revises: ab1200000026
Create Date: 2026-12-26

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "ab1200000027"
down_revision: str | Sequence[str] | None = "ab1200000026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TIME = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.add_column("oauth_tokens", sa.Column("display_name", sa.Text()), schema="spotify")
    op.add_column("oauth_tokens", sa.Column("authorized_at", TIME), schema="spotify")
    op.add_column("oauth_tokens", sa.Column("renewal_failed_at", TIME), schema="spotify")
    op.create_table(
        "spotify_logins",
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("verifier", sa.Text(), nullable=False),
        sa.Column("user_subject", sa.Text(), nullable=False),
        sa.Column("redirect_uri", sa.Text(), nullable=False),
        sa.Column("expires_at", TIME, nullable=False),
        sa.PrimaryKeyConstraint("state", name=op.f("pk_spotify_logins")),
        schema="ops",
    )


def downgrade() -> None:
    op.drop_table("spotify_logins", schema="ops")
    for column in ("renewal_failed_at", "authorized_at", "display_name"):
        op.drop_column("oauth_tokens", column, schema="spotify")
