"""move the Spotify tables into the spotify schema

Enum types, alembic_version and the public.blue_tracks view stay in public. The view follows
its tables by OID, so it is neither dropped nor recreated.

Revision ID: ab1200000005
Revises: ab1200000004
Create Date: 2026-12-18

"""

from collections.abc import Sequence

from alembic import op

revision: str = "ab1200000005"
down_revision: str | Sequence[str] | None = "ab1200000004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "spotify"
TABLES = (
    "artists",
    "artist_external_ids",
    "genres",
    "artist_genres",
    "artist_images",
    "albums",
    "album_external_ids",
    "album_images",
    "album_copyrights",
    "album_artists",
    "artist_albums",
    "album_markets",
    "tracks",
    "rate_limits",
    "playlists",
    "playlist_external_ids",
    "playlist_images",
    "playlist_tracks",
    "track_external_ids",
    "track_artists",
    "track_markets",
    "raw_payloads",
    "oauth_tokens",
    "tasks",
    "task_entities",
    "catalog_completions",
)


def upgrade() -> None:
    op.execute(f"CREATE SCHEMA {SCHEMA}")
    for table in TABLES:
        op.execute(f"ALTER TABLE public.{table} SET SCHEMA {SCHEMA}")


def downgrade() -> None:
    for table in TABLES:
        op.execute(f"ALTER TABLE {SCHEMA}.{table} SET SCHEMA public")
    op.execute(f"DROP SCHEMA {SCHEMA}")
