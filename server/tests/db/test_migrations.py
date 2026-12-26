"""Migration round trip, run against a throwaway database on the same server."""

import asyncio
import sys
from collections.abc import AsyncIterator

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, inspect, text
from sqlalchemy.ext.asyncio import create_async_engine

from uyemanager.infra.db.bandcamp import models as _bandcamp_models  # noqa: F401
from uyemanager.infra.db.catalog import models as _catalog_models  # noqa: F401
from uyemanager.infra.db.discogs import models as _discogs_models  # noqa: F401
from uyemanager.infra.db.jobs import models as _job_models  # noqa: F401
from uyemanager.infra.db.models import (
    Base,
)
from uyemanager.utils.misc import (
    find_project_root,
)

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

SCRATCH_DB = "migration_round_trip"


async def run_alembic(action: str, dsn: str, revision: str | None = None) -> None:
    """Alembic's async env.py calls asyncio.run(), so it must not run on the test loop."""
    config = alembic_config(dsn)
    if revision is None:
        await asyncio.to_thread(getattr(command, action), config)
    else:
        await asyncio.to_thread(getattr(command, action), config, revision)


def alembic_config(dsn: str) -> Config:
    config = Config(str(find_project_root() / "alembic.ini"))
    config.set_main_option("script_location", str(find_project_root() / "migrations"))
    config.set_main_option("sqlalchemy.url", dsn.replace("%", "%%"))
    return config


@pytest.fixture
async def scratch_dsn(postgres_dsn: str) -> AsyncIterator[str]:
    admin = create_async_engine(postgres_dsn, isolation_level="AUTOCOMMIT")
    async with admin.connect() as connection:
        await connection.execute(text(f'DROP DATABASE IF EXISTS "{SCRATCH_DB}" WITH (FORCE)'))
        await connection.execute(text(f'CREATE DATABASE "{SCRATCH_DB}"'))
    try:
        yield postgres_dsn.rsplit("/", 1)[0] + f"/{SCRATCH_DB}"
    finally:
        async with admin.connect() as connection:
            await connection.execute(text(f'DROP DATABASE IF EXISTS "{SCRATCH_DB}" WITH (FORCE)'))
        await admin.dispose()


OWNED_SCHEMAS = ("spotify", "discogs", "bandcamp", "catalog", "ops", "published", "curation")


def _all_tables(sync: Connection) -> set[str]:
    inspector = inspect(sync)
    return {
        f"{schema}.{name}" if schema else name
        for schema in (None, *(s for s in inspector.get_schema_names() if s in OWNED_SCHEMAS))
        for name in inspector.get_table_names(schema=schema)
    }


async def table_names(dsn: str) -> set[str]:
    """Schema-qualified names; tables in the default schema are left bare."""
    engine = create_async_engine(dsn)
    try:
        async with engine.connect() as connection:
            return await connection.run_sync(_all_tables)
    finally:
        await engine.dispose()


async def schema_names(dsn: str) -> set[str]:
    engine = create_async_engine(dsn)
    try:
        async with engine.connect() as connection:
            return set(await connection.run_sync(lambda sync: inspect(sync).get_schema_names()))
    finally:
        await engine.dispose()


async def catalog_views(dsn: str) -> set[str]:
    engine = create_async_engine(dsn)
    try:
        async with engine.connect() as connection:
            return set(
                await connection.run_sync(lambda sync: inspect(sync).get_view_names("catalog"))
            )
    finally:
        await engine.dispose()


async def test_upgrade_creates_every_mapped_table(scratch_dsn: str) -> None:
    await run_alembic("upgrade", scratch_dsn, "head")

    assert {table.fullname for table in Base.metadata.sorted_tables} <= await table_names(
        scratch_dsn
    )


async def test_downgrade_leaves_nothing_behind_and_upgrade_repeats(scratch_dsn: str) -> None:
    await run_alembic("upgrade", scratch_dsn, "head")
    await run_alembic("downgrade", scratch_dsn, "base")

    assert await table_names(scratch_dsn) == {"alembic_version"}
    assert not set(OWNED_SCHEMAS) & await schema_names(scratch_dsn)

    # Re-applying must succeed: enum types are dropped on the way down.
    await run_alembic("upgrade", scratch_dsn, "head")

    tables = await table_names(scratch_dsn)
    assert {
        "spotify.artists",
        "discogs.artists",
        "discogs.release_tracks",
        "bandcamp.releases",
        "bandcamp.tracks",
    } <= tables


async def test_the_bandcamp_migration_steps_down_cleanly(scratch_dsn: str) -> None:
    await run_alembic("upgrade", scratch_dsn, "head")
    assert "bandcamp.releases" in await table_names(scratch_dsn)

    await run_alembic("downgrade", scratch_dsn, "ab1200000007")

    tables = await table_names(scratch_dsn)
    assert not {t for t in tables if t.startswith("bandcamp.")}
    assert "bandcamp" not in await schema_names(scratch_dsn)
    assert {"spotify.artists", "discogs.releases"} <= tables

    await run_alembic("upgrade", scratch_dsn, "head")

    assert "bandcamp.account_listings" in await table_names(scratch_dsn)


async def test_the_discography_views_step_down_and_up(scratch_dsn: str) -> None:
    await run_alembic("upgrade", scratch_dsn, "head")
    both = {"artist_discography", "label_discography"}
    assert await catalog_views(scratch_dsn) == both

    await run_alembic("downgrade", scratch_dsn, "ab1200000009")
    assert await catalog_views(scratch_dsn) == set()
    assert "catalog.match_decisions" in await table_names(scratch_dsn)

    await run_alembic("upgrade", scratch_dsn, "head")
    assert await catalog_views(scratch_dsn) == both


async def test_the_track_tables_step_down_and_up(scratch_dsn: str) -> None:
    await run_alembic("upgrade", scratch_dsn, "head")

    await run_alembic("downgrade", scratch_dsn, "ab1200000018")
    tables = await table_names(scratch_dsn)
    assert not {t for t in tables if t.startswith("catalog.track")}
    assert "catalog.match_decisions" in tables
    assert "published" not in await schema_names(scratch_dsn)

    await run_alembic("upgrade", scratch_dsn, "head")
    assert "catalog.track_release_items" in await table_names(scratch_dsn)


async def test_models_and_migrations_do_not_drift(scratch_dsn: str) -> None:
    await run_alembic("upgrade", scratch_dsn, "head")

    await run_alembic("check", scratch_dsn)


async def test_names_are_indexed_in_the_order_lists_ask_for(scratch_dsn: str) -> None:
    await run_alembic("upgrade", scratch_dsn, "head")

    engine = create_async_engine(scratch_dsn)
    try:
        async with engine.connect() as connection:
            definitions = await connection.scalars(
                text(
                    "SELECT indexdef FROM pg_indexes"
                    " WHERE schemaname = 'catalog' AND indexname LIKE '%_folded' ORDER BY 1"
                )
            )
            found = [line.split(" USING btree ")[1] for line in definitions]
    finally:
        await engine.dispose()

    assert found == [
        '(published.fold(name) COLLATE "C", id)',
        '(published.fold(name) COLLATE "C", id)',
        '(published.fold(title) COLLATE "C", id)',
    ]


async def test_enums_and_version_table_stay_in_public(scratch_dsn: str) -> None:
    await run_alembic("upgrade", scratch_dsn, "head")

    engine = create_async_engine(scratch_dsn)
    try:
        async with engine.connect() as connection:
            enum_schemas = {
                row[0]
                for row in await connection.execute(
                    text(
                        "SELECT n.nspname FROM pg_type t"
                        " JOIN pg_namespace n ON n.oid = t.typnamespace"
                        " WHERE t.typname IN ('data_source', 'task_status', 'album_type')"
                    )
                )
            }
            leftovers = (
                await connection.execute(
                    text("SELECT count(*) FROM pg_tables WHERE schemaname = 'public'")
                )
            ).scalar_one()
    finally:
        await engine.dispose()

    assert enum_schemas == {"public"}
    assert leftovers == 1  # alembic_version only


async def test_a_search_path_that_starts_with_our_schema_is_not_drift(scratch_dsn: str) -> None:
    """The default ``"$user", public`` does that when the database user is called spotify."""
    engine = create_async_engine(scratch_dsn)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(f'ALTER DATABASE "{SCRATCH_DB}" SET search_path = spotify, public')
            )
    finally:
        await engine.dispose()
    await run_alembic("upgrade", scratch_dsn, "head")

    await run_alembic("check", scratch_dsn)

    await run_alembic("downgrade", scratch_dsn, "base")
    assert await table_names(scratch_dsn) == {"alembic_version"}


async def test_servers_that_start_at_once_migrate_one_after_another(scratch_dsn: str) -> None:
    """Each runs in a process of its own: Alembic keeps what it migrates in module globals."""
    script = (
        "import asyncio, sys; from uyemanager.infra.db.migrations import upgrade_database as up;"
        " asyncio.run(up(sys.argv[1]))"
    )
    processes = [
        await asyncio.create_subprocess_exec(sys.executable, "-c", script, scratch_dsn)
        for _ in range(3)
    ]

    assert [await process.wait() for process in processes] == [0, 0, 0]
    assert await table_names(scratch_dsn)
