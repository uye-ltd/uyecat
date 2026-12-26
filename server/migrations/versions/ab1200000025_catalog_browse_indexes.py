"""catalog: indexes for reading artists, labels and releases by name

Revision ID: ab1200000025
Revises: ab1200000024
Create Date: 2026-12-26

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "ab1200000025"
down_revision: str | Sequence[str] | None = "ab1200000024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Table of the schema catalog and the column that names its rows.
_NAMED = (("artists", "name"), ("labels", "name"), ("release_groups", "title"))


def upgrade() -> None:
    for table, column in _NAMED:
        # The order of a list by name, which is also how a beginning of a name is found.
        op.create_index(
            f"ix_{table}_folded",
            table,
            [sa.text(f'(published.fold({column}) COLLATE "C")'), "id"],
            schema="catalog",
        )
        op.create_index(
            f"ix_{table}_words",
            table,
            [sa.text(f"to_tsvector('simple', published.search_words({column}))")],
            schema="catalog",
            postgresql_using="gin",
        )


def downgrade() -> None:
    for table, _ in _NAMED:
        op.drop_index(f"ix_{table}_words", table, schema="catalog")
        op.drop_index(f"ix_{table}_folded", table, schema="catalog")
