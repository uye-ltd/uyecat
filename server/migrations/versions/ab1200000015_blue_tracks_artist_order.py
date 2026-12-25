"""give artists that share a position a fixed order in public.blue_tracks

Revision ID: ab1200000015
Revises: ab1200000014
Create Date: 2026-12-22

"""

from collections.abc import Sequence

from alembic import op

revision: str = "ab1200000015"
down_revision: str | Sequence[str] | None = "ab1200000014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        CREATE OR REPLACE VIEW public.blue_tracks AS
        WITH source AS (
            SELECT
                string_agg(ar.name, ', ' ORDER BY ta.position, ar.id) AS artists,
                t.name AS track,
                NULLIF(al.name, '') AS album,
                EXTRACT(YEAR FROM al.release_date)::int AS year,
                al.release_date,
                al.id AS album_id,
                al.album_type,
                al.label,
                t.duration_ms,
                t.isrc,
                t.explicit,
                tx.external_id AS spotify_id
            FROM spotify.tracks t
            JOIN spotify.track_external_ids tx ON tx.track_id = t.id AND tx.source = 'spotify'
            LEFT JOIN spotify.albums al ON al.id = t.album_id
            LEFT JOIN spotify.track_artists ta ON ta.track_id = t.id
            LEFT JOIN spotify.artists ar ON ar.id = ta.artist_id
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
                       'cover_url', cover.url,
                       'isrc', NULLIF(isrc, ''),
                       'explicit', explicit
                   )
                   ORDER BY release_date NULLS LAST, spotify_id COLLATE "C"
               ) AS versions
        FROM source
        LEFT JOIN LATERAL (
            SELECT url
            FROM spotify.album_images image
            WHERE image.album_id = source.album_id
            ORDER BY image.position, image.url
            LIMIT 1
        ) cover ON true
        GROUP BY artists, track
        ORDER BY artists, track
    """)


def downgrade() -> None:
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
                t.isrc,
                t.explicit,
                tx.external_id AS spotify_id
            FROM spotify.tracks t
            JOIN spotify.track_external_ids tx ON tx.track_id = t.id AND tx.source = 'spotify'
            LEFT JOIN spotify.albums al ON al.id = t.album_id
            LEFT JOIN spotify.track_artists ta ON ta.track_id = t.id
            LEFT JOIN spotify.artists ar ON ar.id = ta.artist_id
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
                       'cover_url', cover.url,
                       'isrc', NULLIF(isrc, ''),
                       'explicit', explicit
                   )
                   ORDER BY release_date NULLS LAST, spotify_id COLLATE "C"
               ) AS versions
        FROM source
        LEFT JOIN LATERAL (
            SELECT url
            FROM spotify.album_images image
            WHERE image.album_id = source.album_id
            ORDER BY image.position, image.url
            LIMIT 1
        ) cover ON true
        GROUP BY artists, track
        ORDER BY artists, track
    """)
