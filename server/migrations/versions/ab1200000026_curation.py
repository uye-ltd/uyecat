"""curation: the user's tags, notes, favourites and hidden entries

Rows name source records, not catalog ids, so they outlive every build. Writing them takes no
more than the rights on rows.

Revision ID: ab1200000026
Revises: ab1200000025
Create Date: 2026-12-26

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "ab1200000026"
down_revision: str | Sequence[str] | None = "ab1200000025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "curation"
TIME = sa.DateTime(timezone=True)


def _record(table: str) -> list[sa.Column[str] | sa.CheckConstraint]:
    """Return the columns that name a source record, and what they may hold."""
    return [
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("source_key", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "kind IN ('artist', 'label', 'group', 'track')", name=op.f(f"ck_{table}_kind")
        ),
        sa.CheckConstraint(
            "source IN ('spotify', 'discogs', 'bandcamp')", name=op.f(f"ck_{table}_source")
        ),
    ]


def upgrade() -> None:
    op.execute(f"CREATE SCHEMA {SCHEMA}")
    op.create_table(
        "marks",
        *_record("marks"),
        sa.Column("favourite", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("hidden", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("note", sa.Text(), server_default="", nullable=False),
        sa.Column("noted_at", TIME, nullable=True),
        sa.PrimaryKeyConstraint("kind", "source", "source_key", name=op.f("pk_marks")),
        schema=SCHEMA,
    )
    op.create_table(
        "tags",
        *_record("tags"),
        sa.Column("tag_key", sa.Text(), nullable=False),
        sa.Column("tag", sa.Text(), nullable=False),
        sa.Column("tagged_at", TIME, server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("kind", "source", "source_key", "tag_key", name=op.f("pk_tags")),
        schema=SCHEMA,
    )
    op.create_index("ix_tags_tag_key", "tags", ["tag_key", "kind"], schema=SCHEMA)


def downgrade() -> None:
    # The user's data goes with it: only `db reset` carries it across.
    op.execute(f"DROP SCHEMA {SCHEMA} CASCADE")
