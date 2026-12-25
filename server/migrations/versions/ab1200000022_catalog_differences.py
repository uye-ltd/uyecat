"""what a differential catalog build needs: a change log, the state of the last build, added_at

``catalog.changes`` gets a row from every transaction that writes a table the build reads. The
triggers insert, instead of raising a counter, for two reasons: transactions never wait for each
other, and a row is visible exactly when the data it announces is. A build deletes the rows it can
see, so whatever commits while it runs stays announced for the next one.

``added_at`` gets a provisional value here. ``build_state`` starts empty, so the next build runs
and puts the right one.

Revision ID: ab1200000022
Revises: ab1200000021
Create Date: 2026-12-25

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "ab1200000022"
down_revision: str | Sequence[str] | None = "ab1200000021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "catalog"
DATED = ("artists", "labels", "release_groups", "releases", "tracks")
# Every table the build reads, by what a change of it is announced as. A build under a role that
# may read no other table is tested, so a table forgotten here is noticed.
WATCHED = {
    "spotify": (
        "artists",
        "artist_external_ids",
        "artist_genres",
        "artist_albums",
        "genres",
        "albums",
        "album_external_ids",
        "album_artists",
        "album_images",
        "album_tracks",
        "tracks",
        "track_external_ids",
        "track_artists",
        "task_entities",
    ),
    "discogs": (
        "artists",
        "labels",
        "masters",
        "releases",
        "release_artists",
        "release_labels",
        "release_formats",
        "release_identifiers",
        "release_tracks",
        "release_listings",
        "master_listings",
        "task_entities",
    ),
    "bandcamp": ("accounts", "releases", "tracks", "release_tags", "task_entities"),
    "decisions": ("match_decisions",),
}
TRIGGER = "note_catalog_change"


def _watched() -> list[tuple[str, str]]:
    return [
        (origin, f"{SCHEMA if origin == 'decisions' else origin}.{table}")
        for origin, tables in WATCHED.items()
        for table in tables
    ]


def upgrade() -> None:
    op.create_table(
        "changes",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("origin", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "origin IN ('spotify', 'discogs', 'bandcamp', 'decisions')",
            name=op.f("ck_changes_origin"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_changes")),
        schema=SCHEMA,
    )
    op.create_table(
        "build_state",
        sa.Column("id", sa.SmallInteger(), autoincrement=False, nullable=False),
        sa.Column("rules_version", sa.Integer(), nullable=False),
        sa.Column("built_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("id = 1", name=op.f("ck_build_state_single")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_build_state")),
        schema=SCHEMA,
    )
    # A setting that ends with the transaction, or with the savepoint that is rolled back, is what
    # keeps it to one row per transaction and origin.
    op.execute(f"""
        CREATE FUNCTION {SCHEMA}.note_change() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            noted text := 'uyecat.noted_' || TG_ARGV[0];
        BEGIN
            IF coalesce(current_setting(noted, true), '') = '' THEN
                INSERT INTO {SCHEMA}.changes (origin) VALUES (TG_ARGV[0]);
                PERFORM set_config(noted, 'yes', true);
            END IF;
            RETURN NULL;
        END $$
        """)
    for origin, table in _watched():
        op.execute(
            f"CREATE TRIGGER {TRIGGER} AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON {table}"
            f" FOR EACH STATEMENT EXECUTE FUNCTION {SCHEMA}.note_change('{origin}')"
        )

    for table in DATED:
        op.add_column(
            table,
            sa.Column(
                "added_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            schema=SCHEMA,
        )
        op.alter_column(table, "added_at", server_default=None, schema=SCHEMA)
        # Read backwards for the newest first.
        op.create_index(f"ix_{table}_added_at", table, ["added_at", "id"], schema=SCHEMA)


def downgrade() -> None:
    for table in DATED:
        op.drop_index(f"ix_{table}_added_at", table, schema=SCHEMA)
        op.drop_column(table, "added_at", schema=SCHEMA)
    for _, table in _watched():
        op.execute(f"DROP TRIGGER {TRIGGER} ON {table}")
    op.execute(f"DROP FUNCTION {SCHEMA}.note_change()")
    for table in ("build_state", "changes"):
        op.drop_table(table, schema=SCHEMA)
