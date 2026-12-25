"""add blue tracks view

Revision ID: 9c73a4b1d2e6
Revises: 5ba2299c4a4a
Create Date: 2026-09-23

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "9c73a4b1d2e6"
down_revision: str | Sequence[str] | None = "5ba2299c4a4a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE VIEW blue_tracks AS
        WITH main AS (
            SELECT
                string_agg(ar.name, ', ' ORDER BY ta.position) AS artists,
                t.name AS track,
                NULLIF(al.name, '') AS album,
                EXTRACT(YEAR FROM al.release_date)::int AS year,
                al.album_type,
                al.label,
                t.disc_number || '.' || t.track_number AS pos,
                (t.duration_ms / 60000) || ':'
                    || lpad(((t.duration_ms / 1000) % 60)::text, 2, '0') AS duration,
                t.explicit,
                t.popularity,
                t.isrc,
                tx.external_id AS spotify_id,
                'https://open.spotify.com/track/' || tx.external_id AS url,
                t.linked_from_id AS relinked_from
            FROM tracks t
            JOIN track_external_ids tx
                ON tx.track_id = t.id AND tx.source = 'spotify'
            LEFT JOIN albums al ON al.id = t.album_id
            LEFT JOIN track_artists ta ON ta.track_id = t.id
            LEFT JOIN artists ar ON ar.id = ta.artist_id
            WHERE t.name ILIKE '%blue%' AND t.name NOT ILIKE '%blues%'
            GROUP BY t.id, al.id, tx.external_id
            ORDER BY artists, year NULLS LAST, t.name
        )
        SELECT artists, track, min(album) AS album, min(year) AS year
        FROM main
        GROUP BY artists, track
        ORDER BY artists, track
        """
    )


def downgrade() -> None:
    op.execute("DROP VIEW blue_tracks")
