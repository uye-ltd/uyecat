"""Expose playback versions for each blue_tracks catalog entry."""

from alembic import op

revision = "ab1200000004"
down_revision = "ab1200000003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE OR REPLACE VIEW public.blue_tracks AS
        WITH source AS (
            SELECT
                string_agg(ar.name, ', ' ORDER BY ta.position) AS artists,
                t.name AS track,
                NULLIF(al.name, '') AS album,
                EXTRACT(YEAR FROM al.release_date)::int AS year,
                al.release_date,
                al.id AS album_id,
                al.album_type,
                al.label,
                t.duration_ms,
                tx.external_id AS spotify_id
            FROM public.tracks t
            JOIN public.track_external_ids tx ON tx.track_id = t.id AND tx.source = 'spotify'
            LEFT JOIN public.albums al ON al.id = t.album_id
            LEFT JOIN public.track_artists ta ON ta.track_id = t.id
            LEFT JOIN public.artists ar ON ar.id = ta.artist_id
            WHERE t.name ILIKE '%blue%' AND t.name NOT ILIKE '%blues%'
            GROUP BY t.id, al.id, tx.external_id
        )
        SELECT artists, track, min(album) AS album, min(year) AS year,
               encode(sha256(convert_to(jsonb_build_array(artists, track)::text, 'UTF8')),
                      'hex') AS catalog_id,
               jsonb_agg(
                   jsonb_build_object(
                       'spotify_id', spotify_id,
                       'album', album,
                       'year', year,
                       'duration_ms', duration_ms,
                       'label', label,
                       'album_type', album_type,
                       'cover_url', cover.url
                   )
                   ORDER BY release_date NULLS LAST, spotify_id COLLATE "C"
               ) AS versions
        FROM source
        LEFT JOIN LATERAL (
            SELECT url
            FROM public.album_images image
            WHERE image.album_id = source.album_id
            ORDER BY image.position, image.url
            LIMIT 1
        ) cover ON true
        GROUP BY artists, track
        ORDER BY artists, track
        """)


def downgrade() -> None:
    # PostgreSQL requires recreating the view to remove appended columns.
    op.execute("DROP VIEW public.blue_tracks")
    op.execute("""
        CREATE VIEW public.blue_tracks AS
        WITH source AS (
            SELECT
                string_agg(ar.name, ', ' ORDER BY ta.position) AS artists,
                t.name AS track,
                NULLIF(al.name, '') AS album,
                EXTRACT(YEAR FROM al.release_date)::int AS year
            FROM public.tracks t
            JOIN public.track_external_ids tx ON tx.track_id = t.id AND tx.source = 'spotify'
            LEFT JOIN public.albums al ON al.id = t.album_id
            LEFT JOIN public.track_artists ta ON ta.track_id = t.id
            LEFT JOIN public.artists ar ON ar.id = ta.artist_id
            WHERE t.name ILIKE '%blue%' AND t.name NOT ILIKE '%blues%'
            GROUP BY t.id, al.id, tx.external_id
        )
        SELECT artists, track, min(album) AS album, min(year) AS year
        FROM source
        GROUP BY artists, track
        ORDER BY artists, track
        """)
