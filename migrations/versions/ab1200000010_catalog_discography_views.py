"""add the discography views of the catalog

Plain views: they hold nothing, so the build replaces the tables under them as before. Every
list is gathered in its own lateral subquery, never by joining two lists to one row, and every
subquery is an index lookup, so reading one artist or label does not scan the catalog.

Revision ID: ab1200000010
Revises: ab1200000009
Create Date: 2026-12-18

"""

from collections.abc import Sequence

from alembic import op

revision: str = "ab1200000010"
down_revision: str | Sequence[str] | None = "ab1200000009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        CREATE VIEW catalog.artist_discography AS
        SELECT a.id AS artist_id,
               a.name AS artist_name,
               g.id AS group_id,
               g.title,
               g.type,
               g.year,
               ga.role,
               edition.editions,
               label.labels,
               link.source_ids
        FROM catalog.artists a
        JOIN catalog.group_artists ga ON ga.artist_id = a.id
        JOIN catalog.release_groups g ON g.id = ga.group_id
        CROSS JOIN LATERAL (
            SELECT count(*) AS editions FROM catalog.releases r WHERE r.group_id = g.id
        ) edition
        CROSS JOIN LATERAL (
            SELECT coalesce(array_agg(DISTINCT l.name ORDER BY l.name), '{}') AS labels
            FROM catalog.releases r
            JOIN catalog.release_labels rl ON rl.release_id = r.id
            JOIN catalog.labels l ON l.id = rl.label_id
            WHERE r.group_id = g.id
        ) label
        CROSS JOIN LATERAL (
            SELECT coalesce(jsonb_object_agg(k.source, k.keys), '{}') AS source_ids
            FROM (
                SELECT gl.source, jsonb_agg(gl.source_key ORDER BY gl.source_key) AS keys
                FROM catalog.group_links gl
                WHERE gl.group_id = g.id AND gl.status <> 'pending'
                GROUP BY gl.source
            ) k
        ) link
        """)
    op.execute("""
        COMMENT ON VIEW catalog.artist_discography IS
        'One row per (artist_id, group_id): an artist and a release group it is credited on (role main) or only heard on (role appearance). editions counts the releases of the group, labels are the distinct names over all of them, source_ids maps a source to the keys of the group there. Pending links are not ids.'
        """)
    op.execute("""
        CREATE VIEW catalog.label_discography AS
        SELECT l.id AS label_id,
               l.name AS label_name,
               nullif(rl.catno, '') AS catno,
               g.id AS group_id,
               g.title,
               credit.artists,
               r.year,
               r.id AS release_id,
               nullif(array_to_string(r.formats, ' + '), '') AS format,
               r.country,
               link.sources
        FROM catalog.labels l
        JOIN catalog.release_labels rl ON rl.label_id = l.id
        JOIN catalog.releases r ON r.id = rl.release_id
        JOIN catalog.release_groups g ON g.id = r.group_id
        CROSS JOIN LATERAL (
            SELECT coalesce(array_agg(c.name ORDER BY c.position), '{}') AS artists
            FROM (
                SELECT ga.name, min(ga.position) AS position
                FROM catalog.group_artists ga
                WHERE ga.group_id = g.id AND ga.role = 'main'
                GROUP BY ga.name
            ) c
        ) credit
        CROSS JOIN LATERAL (
            SELECT coalesce(array_agg(DISTINCT k.source ORDER BY k.source), '{}') AS sources
            FROM catalog.release_links k
            WHERE k.release_id = r.id AND k.status <> 'pending'
        ) link
        """)
    op.execute("""
        COMMENT ON VIEW catalog.label_discography IS
        'One row per (label_id, release_id, catno): an edition on a label under one catalogue number, so a release with two numbers on a label has two rows. title and artists are those of the group, year is that of the edition. sources lists who describes this edition. Pending links do not count.'
        """)


def downgrade() -> None:
    op.execute("DROP VIEW catalog.label_discography")
    op.execute("DROP VIEW catalog.artist_discography")
