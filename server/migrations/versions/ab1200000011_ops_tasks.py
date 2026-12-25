"""one task journal for every source: ops.tasks

``spotify.tasks`` moves to the ``ops`` schema as it is: ids, the self reference, its indexes and
the foreign key from ``spotify.task_entities`` follow the table, and no link is rewritten.
``kind`` stops being an enum, because each source has kinds of its own and a CHECK can say which
pairs make sense.

Revision ID: ab1200000011
Revises: ab1200000010
Create Date: 2026-12-19

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op
from alembic.util import CommandError

revision: str = "ab1200000011"
down_revision: str | Sequence[str] | None = "ab1200000010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Set on the Config object by `db reset`, which erases everything on purpose. It is not an
# environment variable or an `-x` argument, so a plain downgrade cannot carry it.
ERASE_TASKS = "erase_tasks_of_other_sources"

# In the order the enum had: older migrations added the values one by one.
SPOTIFY_KINDS = (
    "artist_catalog",
    "followed_artists",
    "saved_tracks",
    "saved_albums",
    "my_playlists",
    "playlist",
    "deepen",
    "label",
)
KINDS = {
    "spotify": SPOTIFY_KINDS,
    "discogs": ("artist_catalog", "label"),
    "bandcamp": ("account", "release"),
    "catalog": ("catalog_build",),
}
ENTITY_TYPES = {
    "discogs": ("artist", "label", "master", "release"),
    "bandcamp": ("account", "album", "track"),
}


def _quoted(values: Sequence[str]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def _create_task_entities(schema: str) -> None:
    op.create_table(
        "task_entities",
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("entity_type", sa.Text(), nullable=False),
        sa.Column("entity_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            f"entity_type IN ({_quoted(ENTITY_TYPES[schema])})",
            name=op.f("ck_task_entities_entity_type"),
        ),
        sa.CheckConstraint(
            "role IN ('target', 'member', 'discovered')", name=op.f("ck_task_entities_role")
        ),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["ops.tasks.id"],
            name=op.f("fk_task_entities_task_id_tasks"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "task_id", "entity_type", "entity_id", name=op.f("pk_task_entities")
        ),
        schema=schema,
    )
    op.create_index(
        "ix_task_entities_entity_type_entity_id",
        "task_entities",
        ["entity_type", "entity_id"],
        schema=schema,
    )


def upgrade() -> None:
    op.execute("CREATE SCHEMA ops")
    op.execute("ALTER TABLE spotify.tasks SET SCHEMA ops")
    # The default only fills the rows that exist; from here on every task names its source.
    op.execute("ALTER TABLE ops.tasks ADD COLUMN source text NOT NULL DEFAULT 'spotify'")
    op.execute("ALTER TABLE ops.tasks ALTER COLUMN source DROP DEFAULT")
    op.execute("ALTER TABLE ops.tasks ALTER COLUMN kind TYPE text USING kind::text")
    op.execute("DROP TYPE public.task_kind")
    pairs = " OR ".join(
        f"(source = '{source}' AND kind IN ({_quoted(kinds)}))" for source, kinds in KINDS.items()
    )
    op.execute(
        f"ALTER TABLE ops.tasks ADD CONSTRAINT ck_tasks_source CHECK (source IN ({_quoted(tuple(KINDS))}))"
    )
    op.execute(f"ALTER TABLE ops.tasks ADD CONSTRAINT ck_tasks_source_kind CHECK ({pairs})")
    op.create_index(
        "ix_tasks_source_kind_started_at", "tasks", ["source", "kind", "started_at"], schema="ops"
    )
    for schema in ENTITY_TYPES:
        _create_task_entities(schema)


def _other_sources_must_be_empty() -> None:
    """The old table has no room for other sources' tasks, and losing them is not our choice."""
    connection = op.get_bind()
    op.execute("LOCK TABLE ops.tasks IN ACCESS EXCLUSIVE MODE")
    if context.config.attributes.get(ERASE_TASKS) is True:
        op.execute("DELETE FROM ops.tasks WHERE source <> 'spotify'")
        return
    found = connection.execute(
        sa.text(
            "SELECT source, count(*) FROM ops.tasks WHERE source <> 'spotify'"
            " GROUP BY source ORDER BY source"
        )
    ).all()
    if found:
        listed = ", ".join(f"{source}: {total}" for source, total in found)
        raise CommandError(
            f"cannot downgrade below {revision}: ops.tasks holds the history of other sources"
            f" ({listed}), which the older schema cannot store. Nothing was changed. To go on,"
            " export those rows if you need them and delete them:"
            " DELETE FROM ops.tasks WHERE source <> 'spotify'"
        )


def downgrade() -> None:
    _other_sources_must_be_empty()
    for schema in ENTITY_TYPES:
        op.execute(f"DROP TABLE {schema}.task_entities")
    op.execute("DROP INDEX ops.ix_tasks_source_kind_started_at")
    op.execute("ALTER TABLE ops.tasks DROP CONSTRAINT ck_tasks_source_kind")
    op.execute("ALTER TABLE ops.tasks DROP CONSTRAINT ck_tasks_source")
    op.execute("ALTER TABLE ops.tasks DROP COLUMN source")
    op.execute(f"CREATE TYPE public.task_kind AS ENUM ({_quoted(SPOTIFY_KINDS)})")
    op.execute(
        "ALTER TABLE ops.tasks ALTER COLUMN kind TYPE public.task_kind"
        " USING kind::public.task_kind"
    )
    op.execute("ALTER TABLE ops.tasks SET SCHEMA spotify")
    op.execute("DROP SCHEMA ops")
