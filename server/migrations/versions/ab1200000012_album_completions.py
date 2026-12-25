"""which albums are stored in full, so that a resumed run does not fetch them again

``albums.tracks_synced_at`` goes: nothing ever wrote it.

Revision ID: ab1200000012
Revises: ab1200000011
Create Date: 2026-12-22

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "ab1200000012"
down_revision: str | Sequence[str] | None = "ab1200000011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "album_completions",
        sa.Column("album_id", sa.BigInteger(), nullable=False),
        sa.Column("profile", sa.Text(), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["album_id"],
            ["spotify.albums.id"],
            name=op.f("fk_album_completions_album_id_albums"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("album_id", "profile", name=op.f("pk_album_completions")),
        schema="spotify",
    )
    op.drop_column("albums", "tracks_synced_at", schema="spotify")


def downgrade() -> None:
    op.add_column(
        "albums",
        sa.Column("tracks_synced_at", sa.DateTime(timezone=True), nullable=True),
        schema="spotify",
    )
    op.drop_table("album_completions", schema="spotify")
