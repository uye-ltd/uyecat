"""Allow Bandcamp artist and label searches as task kinds.

Revision ID: ab1200000016
Revises: ab1200000015
Create Date: 2026-12-23

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op
from alembic.util import CommandError

revision: str = "ab1200000016"
down_revision: str | Sequence[str] | None = "ab1200000015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Set on the Config object by `db reset`, like in ab1200000011.
ERASE_TASKS = "erase_tasks_of_other_sources"

_KINDS = {
    "spotify": (
        "artist_catalog",
        "followed_artists",
        "saved_tracks",
        "saved_albums",
        "my_playlists",
        "playlist",
        "deepen",
        "label",
    ),
    "discogs": ("artist_catalog", "label"),
    "bandcamp": ("account", "release", "artist", "label"),
    "catalog": ("catalog_build",),
}
_PREVIOUS = {
    **_KINDS,
    "bandcamp": ("account", "release"),
}


def _quoted(values: Sequence[str]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def _pairs(kinds: dict[str, Sequence[str]]) -> str:
    return " OR ".join(
        f"(source = '{source}' AND kind IN ({_quoted(values)}))" for source, values in kinds.items()
    )


def _replace_kinds(kinds: dict[str, Sequence[str]]) -> None:
    op.execute("ALTER TABLE ops.tasks DROP CONSTRAINT ck_tasks_source_kind")
    op.execute(f"ALTER TABLE ops.tasks ADD CONSTRAINT ck_tasks_source_kind CHECK ({_pairs(kinds)})")


def upgrade() -> None:
    _replace_kinds(_KINDS)


def _search_tasks_must_be_empty() -> None:
    """The old check has no room for search tasks, and losing them is not our choice."""
    connection = op.get_bind()
    op.execute("LOCK TABLE ops.tasks IN ACCESS EXCLUSIVE MODE")
    if context.config.attributes.get(ERASE_TASKS) is True:
        op.execute("DELETE FROM ops.tasks WHERE source = 'bandcamp' AND kind IN ('artist', 'label')")
        return
    total = connection.execute(
        sa.text(
            "SELECT count(*) FROM ops.tasks"
            " WHERE source = 'bandcamp' AND kind IN ('artist', 'label')"
        )
    ).scalar_one()
    if total:
        raise CommandError(
            f"cannot downgrade below {revision}: ops.tasks holds the history of Bandcamp artist"
            f" and label searches (bandcamp: {total}), which the older schema cannot store."
            " Nothing was changed. To go on, export those rows if you need them and delete them:"
            " DELETE FROM ops.tasks WHERE source = 'bandcamp' AND kind IN ('artist', 'label')"
        )


def downgrade() -> None:
    _search_tasks_must_be_empty()
    _replace_kinds(_PREVIOUS)
