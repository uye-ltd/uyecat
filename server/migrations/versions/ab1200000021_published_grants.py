"""let the role ``uyecast_app`` read the ``published`` schema

The role belongs to another project, and exists only where that project is installed next to this
one. Where it does not, this revision grants nothing and says so. Once the role is created there,
apply the revision again; ``docs/published.md`` says how.

Revision ID: ab1200000021
Revises: ab1200000020
Create Date: 2026-12-25

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "ab1200000021"
down_revision: str | Sequence[str] | None = "ab1200000020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

READER = "uyecast_app"


def _if_reader_exists(*statements: str) -> None:
    body = "\n".join(f"EXECUTE format('{statement}', current_database());" for statement in statements)
    op.execute(
        sa.text(f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{READER}') THEN
                {body}
            ELSE
                RAISE NOTICE 'role {READER} does not exist, nothing granted or revoked';
            END IF;
        END $$
        """)
    )


def upgrade() -> None:
    _if_reader_exists(
        f"GRANT CONNECT ON DATABASE %I TO {READER}",
        f"GRANT USAGE ON SCHEMA published TO {READER}",
        f"GRANT SELECT ON ALL TABLES IN SCHEMA published TO {READER}",
        # For the views later migrations add. Holds for the role that runs the migrations.
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA published GRANT SELECT ON TABLES TO {READER}",
    )


def downgrade() -> None:
    _if_reader_exists(
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA published REVOKE SELECT ON TABLES FROM {READER}",
        f"REVOKE SELECT ON ALL TABLES IN SCHEMA published FROM {READER}",
        f"REVOKE USAGE ON SCHEMA published FROM {READER}",
        f"REVOKE CONNECT ON DATABASE %I FROM {READER}",
    )
