"""every album that lists a track, not only the one it was last written with

The table starts from ``tracks.album_id``. A link another album lost to it before this revision is
not here: ``uyecat backfill`` restores it from the stored payloads.

Revision ID: ab1200000018
Revises: ab1200000017
Create Date: 2026-12-24

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "ab1200000018"
down_revision: str | Sequence[str] | None = "ab1200000017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "album_tracks",
        sa.Column("album_id", sa.BigInteger(), nullable=False),
        sa.Column("track_id", sa.BigInteger(), nullable=False),
        sa.Column("disc_number", sa.SmallInteger(), nullable=False),
        sa.Column("track_number", sa.SmallInteger(), nullable=False),
        schema="spotify",
    )
    op.execute(
        "INSERT INTO spotify.album_tracks (album_id, track_id, disc_number, track_number)"
        " SELECT album_id, id, disc_number, track_number"
        " FROM spotify.tracks WHERE album_id IS NOT NULL"
    )
    # After the rows, so that indexes are built and references checked once, not row by row.
    op.create_primary_key(
        op.f("pk_album_tracks"), "album_tracks", ["album_id", "track_id"], schema="spotify"
    )
    for column, table in (("album_id", "albums"), ("track_id", "tracks")):
        op.create_foreign_key(
            op.f(f"fk_album_tracks_{column}_{table}"),
            "album_tracks",
            table,
            [column],
            ["id"],
            source_schema="spotify",
            referent_schema="spotify",
            ondelete="CASCADE",
        )
    op.create_index("ix_album_tracks_track_id", "album_tracks", ["track_id"], schema="spotify")
    op.execute("ANALYZE spotify.album_tracks")


def downgrade() -> None:
    op.drop_table("album_tracks", schema="spotify")
