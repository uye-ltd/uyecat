"""Moving `spotify.tasks` to `ops.tasks`: nothing is lost on the way up, down and up again."""

from typing import Any

import pytest
from alembic.util import CommandError
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from tests.db.test_migrations import (
    SCRATCH_DB,
    run_alembic,
    scratch_dsn,
)
from uyecat.domain.models import (
    TASK_KINDS,
    TaskKind,
    TaskSource,
)

__all__ = ["scratch_dsn"]

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

BEFORE = "ab1200000010"
PARENT = "00000000-0000-0000-0000-00000000000a"
CHILD = "00000000-0000-0000-0000-00000000000b"
OTHER = "00000000-0000-0000-0000-00000000000c"


async def sql(dsn: str, *statements: str) -> list[tuple[Any, ...]]:
    """Run statements in one transaction; return the rows of the last one."""
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as connection:
            for statement in statements:
                result = await connection.execute(text(statement))
            return [tuple(row) for row in result] if result.returns_rows else []
    finally:
        await engine.dispose()


def task(schema: str, task_id: str, kind: str, parent: str = "NULL", source: str = "") -> str:
    column, value = (", source", f", '{source}'") if source else ("", "")
    return (
        f"INSERT INTO {schema}.tasks"  # noqa: S608
        f" (id, kind, target, params, parent_id, status, started_at, counters, error{column})"
        f" VALUES ('{task_id}', '{kind}', 'x', '{{\"market\": \"GB\"}}', {parent}, 'partial',"
        f" '2026-01-02', '{{\"albums\": 3}}', 'boom'{value})"
    )


async def fill(dsn: str) -> None:
    await sql(
        dsn,
        task("spotify", PARENT, "deepen"),
        task("spotify", CHILD, "artist_catalog", f"'{PARENT}'"),
        task("spotify", OTHER, "label"),
        "INSERT INTO spotify.task_entities"  # noqa: S608
        " (task_id, entity_type, entity_id, role, first_seen_at, last_seen_at)"
        f" SELECT '{CHILD}', 'artist', n, 'member', '2026-01-03', '2026-01-04'"
        " FROM generate_series(1, 50) n",
    )


async def links(dsn: str) -> tuple[Any, ...]:
    """Return the links and the file that holds them: another file would mean a rewrite."""
    return (
        await sql(dsn, "SELECT * FROM spotify.task_entities ORDER BY entity_id"),
        await sql(dsn, "SELECT pg_relation_filenode('spotify.task_entities')"),
    )


async def shape(dsn: str, schema: str) -> dict[str, Any]:
    table = f"{schema}.tasks"
    return {
        "rows": await sql(dsn, f"SELECT * FROM {table} ORDER BY id"),  # noqa: S608
        "indexes": await sql(
            dsn,
            "SELECT indexname, indexdef FROM pg_indexes"  # noqa: S608
            f" WHERE schemaname = '{schema}' AND tablename = 'tasks' ORDER BY 1",
        ),
        "constraints": await sql(
            dsn,
            "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint"  # noqa: S608
            f" WHERE conrelid = '{table}'::regclass OR confrelid = '{table}'::regclass ORDER BY 1",
        ),
        "columns": await sql(
            dsn,
            "SELECT column_name, udt_name, is_nullable, column_default"  # noqa: S608
            f" FROM information_schema.columns WHERE table_schema = '{schema}'"
            " AND table_name = 'tasks' ORDER BY ordinal_position",
        ),
        "kinds": await sql(
            dsn,
            "SELECT e.enumlabel, n.nspname FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid"
            " JOIN pg_namespace n ON n.oid = t.typnamespace"
            " WHERE t.typname = 'task_kind' ORDER BY e.enumsortorder",
        ),
    }


@pytest.mark.parametrize("search_path", ["public", "spotify, public", "ops, public"])
async def test_tasks_parents_and_links_survive_up_down_and_up(
    scratch_dsn: str, search_path: str
) -> None:
    await run_alembic("upgrade", scratch_dsn, BEFORE)
    await sql(scratch_dsn, f'ALTER DATABASE "{SCRATCH_DB}" SET search_path = {search_path}')
    await fill(scratch_dsn)
    before, linked = await shape(scratch_dsn, "spotify"), await links(scratch_dsn)

    await run_alembic("upgrade", scratch_dsn, "head")

    after = await shape(scratch_dsn, "ops")
    assert await links(scratch_dsn) == linked
    assert [row[:-1] for row in after["rows"]] == before["rows"]
    assert {row[-1] for row in after["rows"]} == {"spotify"}
    assert after["kinds"] == []
    names = {name for name, _ in after["indexes"]}
    assert names == {name for name, _ in before["indexes"]} | {"ix_tasks_source_kind_started_at"}
    assert {name for name, _ in before["constraints"]} < {name for name, _ in after["constraints"]}
    assert ("source", "text", "NO", None) in after["columns"]
    await run_alembic("check", scratch_dsn)

    await run_alembic("downgrade", scratch_dsn, BEFORE)

    assert await shape(scratch_dsn, "spotify") == before
    assert await links(scratch_dsn) == linked
    assert await sql(scratch_dsn, "SELECT 1 FROM pg_namespace WHERE nspname = 'ops'") == []

    await run_alembic("upgrade", scratch_dsn, "head")

    assert await shape(scratch_dsn, "ops") == after
    # The self reference and the links still follow the parent.
    await sql(scratch_dsn, f"DELETE FROM ops.tasks WHERE id = '{PARENT}'")  # noqa: S608
    assert len(await sql(scratch_dsn, "SELECT id FROM ops.tasks")) == 1
    assert await sql(scratch_dsn, "SELECT count(*) FROM spotify.task_entities") == [(0,)]


@pytest.mark.parametrize(
    ("source", "kind"),
    [
        ("discogs", "label"),
        ("bandcamp", "account"),
        ("bandcamp", "artist"),
        ("bandcamp", "label"),
        ("catalog", "catalog_build"),
    ],
)
async def test_a_downgrade_refuses_to_lose_another_sources_tasks(
    scratch_dsn: str, source: str, kind: str
) -> None:
    await run_alembic("upgrade", scratch_dsn, "head")
    await sql(scratch_dsn, task("ops", OTHER, kind, source=source))
    before = await shape(scratch_dsn, "ops")

    with pytest.raises(CommandError, match=f"{source}: 1"):
        await run_alembic("downgrade", scratch_dsn, "base")

    assert await shape(scratch_dsn, "ops") == before
    await run_alembic("check", scratch_dsn)

    await sql(scratch_dsn, "DELETE FROM ops.tasks WHERE source <> 'spotify'")
    await run_alembic("downgrade", scratch_dsn, BEFORE)


async def test_the_check_allows_exactly_the_kinds_of_the_domain(scratch_dsn: str) -> None:
    await run_alembic("upgrade", scratch_dsn, "head")

    allowed: dict[TaskSource, set[TaskKind]] = {source: set() for source in TaskSource}
    for source in TaskSource:
        for kind in TaskKind:
            await sql(scratch_dsn, "DELETE FROM ops.tasks")
            try:
                await sql(scratch_dsn, task("ops", OTHER, kind.value, source=source.value))
            except IntegrityError:
                continue
            allowed[source].add(kind)

    assert allowed == {source: set(kinds) for source, kinds in TASK_KINDS.items()}
    for unknown_source, unknown_kind in (("spotify", "nonsense"), ("elsewhere", "label")):
        with pytest.raises(IntegrityError):
            await sql(scratch_dsn, task("ops", OTHER, unknown_kind, source=unknown_source))
