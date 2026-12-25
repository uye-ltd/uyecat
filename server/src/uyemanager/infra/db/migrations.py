"""Bringing a database up to date from inside the program."""

import asyncio

from alembic import command
from alembic.config import Config
from sqlalchemy import pool, text
from sqlalchemy.ext.asyncio import create_async_engine

from uyemanager.infra.db.engine import (
    report_unavailable,
)
from uyemanager.utils.misc import (
    find_project_root,
)

_LOCK = text("SELECT pg_advisory_xact_lock(hashtext('uyecat:migrations'))")


async def upgrade_database(url: str) -> None:
    """Apply every pending migration. Callers at the same time wait for each other.

    The lock is held by a transaction of its own, since some revisions commit on their way. A
    transaction keeps its server connection also behind a pooler.
    """
    root = find_project_root()
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "migrations"))
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    engine = create_async_engine(url, poolclass=pool.NullPool)
    report_unavailable(engine.sync_engine)
    try:
        async with engine.begin() as connection:
            await connection.execute(_LOCK)
            # Alembic's env.py runs an event loop of its own.
            await asyncio.to_thread(command.upgrade, config, "head")
    finally:
        await engine.dispose()
