"""Allow Bandcamp artist and label searches as task kinds.

Revision ID: ab1200000016
Revises: ab1200000015
Create Date: 2026-12-23

"""

from collections.abc import Sequence

from alembic import op

revision: str = "ab1200000016"
down_revision: str | Sequence[str] | None = "ab1200000015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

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


def downgrade() -> None:
    _replace_kinds(_PREVIOUS)
