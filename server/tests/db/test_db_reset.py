"""`db reset` on a database of its own: what it drops, and what it must never lose."""

import asyncio
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from typer.testing import CliRunner

from tests.conftest import (
    make_settings,
)
from tests.db.test_migrations import (
    alembic_config,
)
from uyemanager.cli.app import (
    app,
)
from uyemanager.cli.commands import (
    db as db_command,
)
from uyemanager.core.settings import (
    DbSettings,
    Settings,
)

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

SCRATCH_DB = "reset_scratch"
TOKEN = (
    "INSERT INTO {schema}.oauth_tokens"
    " (client_id, access_token, refresh_token, expires_at, scopes, obtained_at)"
    " VALUES ('client', 'access', 'refresh', now(), '{{a,b}}', now())"
)
DECISION = (
    "INSERT INTO catalog.match_decisions"
    " (entity_type, left_source, left_key, right_source, right_key, decision, note, decided_at)"
    " VALUES ('artist', 'discogs', '5', 'spotify', '{key}', '{decision}', 'my note', '2026-01-02')"
)


def sql(dsn: str, *statements: str) -> list[tuple[Any, ...]]:
    """Run statements, each in its own transaction; return the rows of the last one."""

    async def main() -> list[tuple[Any, ...]]:
        engine = create_async_engine(dsn, isolation_level="AUTOCOMMIT")
        try:
            async with engine.connect() as connection:
                for statement in statements:
                    result = await connection.execute(text(statement))
                return [tuple(row) for row in result] if result.returns_rows else []
        finally:
            await engine.dispose()

    return asyncio.run(main())


def decisions(dsn: str) -> list[tuple[Any, ...]]:
    return sql(
        dsn,
        "SELECT right_key, decision, note, decided_at::date::text"
        " FROM catalog.match_decisions ORDER BY right_key",
    )


def logins(dsn: str) -> list[tuple[Any, ...]]:
    return sql(dsn, "SELECT client_id, refresh_token, scopes FROM spotify.oauth_tokens")


def has_stash(dsn: str) -> bool:
    return bool(sql(dsn, "SELECT 1 FROM pg_namespace WHERE nspname = 'db_reset_stash'"))


KEPT_DECISION = ("a", "confirm", "my note", "2026-01-02")
KEPT_LOGIN = ("client", "refresh", ["a", "b"])


@pytest.fixture
def scratch(postgres_dsn: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    drop = f'DROP DATABASE IF EXISTS "{SCRATCH_DB}" WITH (FORCE)'
    sql(postgres_dsn, drop, f'CREATE DATABASE "{SCRATCH_DB}"')
    dsn = postgres_dsn.rsplit("/", 1)[0] + f"/{SCRATCH_DB}"
    settings = make_settings()
    patched = Settings(
        api=settings.api,
        db=DbSettings(_env_file=None, url=dsn),  # type: ignore[call-arg]
        scrape=settings.scrape,
        discogs=settings.discogs,
        bandcamp=settings.bandcamp,
    )
    monkeypatch.setattr("uyemanager.cli.runner.get_settings", lambda: patched)
    monkeypatch.setattr(db_command, "alembic_config", lambda: alembic_config(dsn))
    yield dsn
    sql(postgres_dsn, drop)


@pytest.fixture
def reset() -> Callable[..., str]:
    def run(code: int = 0) -> str:
        result = CliRunner().invoke(app, ["db", "reset", "--yes"])
        assert result.exit_code == code, result.output
        return " ".join(result.output.split())

    return run


def test_decisions_logins_and_settings_survive_and_the_rest_does_not(
    scratch: str, reset: Callable[..., str]
) -> None:
    command.upgrade(alembic_config(scratch), "head")
    sql(
        scratch,
        TOKEN.format(schema="spotify"),
        DECISION.format(key="a", decision="confirm"),
        DECISION.format(key="b", decision="reject"),
        "INSERT INTO curation.marks (kind, source, source_key, favourite, note)"
        " VALUES ('artist', 'spotify', 'a', true, 'mine')",
        "INSERT INTO curation.tags (kind, source, source_key, tag_key, tag)"
        " VALUES ('artist', 'spotify', 'a', 'dub', 'Dub')",
        "INSERT INTO ops.settings"
        " VALUES ('slice_requests', '50'), ('spotify_daily_ceiling', 'null')",
        "INSERT INTO ops.jobs (id, goal, request, created_at)"
        " VALUES (gen_random_uuid(), 'saved_albums', '{}', now())",
        "INSERT INTO spotify.artists (name) VALUES ('Gone')",
        "INSERT INTO catalog.artists (name, added_at) VALUES ('Gone', now())",
    )

    output = reset()

    assert "Kept 1 stored login(s)" in output
    assert "Kept 2 match decision(s)" in output
    assert "Kept 2 scan setting(s)" in output
    assert "Kept 2 row(s) of your tags, notes and marks" in output
    assert sql(scratch, "SELECT source_key, favourite, note FROM curation.marks") == [
        ("a", True, "mine")
    ]
    assert sql(scratch, "SELECT tag FROM curation.tags") == [("Dub",)]
    settings = "SELECT key, value::text FROM ops.settings ORDER BY key"
    assert sql(scratch, settings) == [("slice_requests", "50"), ("spotify_daily_ceiling", "null")]
    assert sql(scratch, "SELECT id FROM ops.jobs") == []
    assert decisions(scratch) == [KEPT_DECISION, ("b", "reject", "my note", "2026-01-02")]
    assert logins(scratch) == [KEPT_LOGIN]
    leftovers = "SELECT name FROM spotify.artists UNION ALL SELECT name FROM catalog.artists"
    assert sql(scratch, leftovers) == []
    assert not has_stash(scratch)


@pytest.mark.parametrize(
    ("revision", "token_schema"),
    [(None, None), ("e063d15435af", None), ("ab1200000004", "public"), ("ab1200000008", "spotify")],
)
def test_an_older_database_without_the_tables_can_be_reset(
    scratch: str, reset: Callable[..., str], revision: str | None, token_schema: str | None
) -> None:
    if revision:
        command.upgrade(alembic_config(scratch), revision)
    if token_schema:
        sql(scratch, TOKEN.format(schema=token_schema))

    output = reset()

    assert ("Kept 1 stored login(s)" in output) is bool(token_schema)
    assert "match decision" not in output
    assert logins(scratch) == ([KEPT_LOGIN] if token_schema else [])
    assert decisions(scratch) == []
    assert not has_stash(scratch)


DISCOGS_TASK = (
    "INSERT INTO ops.tasks (id, source, kind, target, params, status, started_at, counters)"
    " VALUES ('00000000-0000-0000-0000-000000000001', 'discogs', 'label', '9', '{}',"
    " 'succeeded', now(), '{}')"
)
DISCOGS_LINK = (
    "INSERT INTO discogs.task_entities"
    " (task_id, entity_type, entity_id, role, first_seen_at, last_seen_at)"
    " VALUES ('00000000-0000-0000-0000-000000000001', 'label', 9, 'target', now(), now())"
)


def test_a_reset_passes_where_a_plain_downgrade_refuses_to_lose_other_sources_tasks(
    scratch: str, reset: Callable[..., str]
) -> None:
    command.upgrade(alembic_config(scratch), "head")
    sql(
        scratch,
        TOKEN.format(schema="spotify"),
        DECISION.format(key="a", decision="confirm"),
        DISCOGS_TASK,
        DISCOGS_LINK,
    )

    refused = CliRunner().invoke(app, ["db", "downgrade", "base"])

    assert refused.exit_code == 1
    assert "discogs: 1" in " ".join(refused.output.split())
    assert sql(scratch, "SELECT source FROM ops.tasks") == [("discogs",)]
    assert sql(scratch, "SELECT entity_id FROM discogs.task_entities") == [(9,)]
    assert decisions(scratch) == [KEPT_DECISION]
    assert logins(scratch) == [KEPT_LOGIN]

    output = reset()

    assert "Kept 1 stored login(s)" in output
    assert "Kept 1 match decision(s)" in output
    assert sql(scratch, "SELECT count(*) FROM ops.tasks") == [(0,)]
    assert decisions(scratch) == [KEPT_DECISION]
    assert logins(scratch) == [KEPT_LOGIN]

    # The permission was for that one reset: a later downgrade refuses again.
    sql(scratch, DISCOGS_TASK)
    assert CliRunner().invoke(app, ["db", "downgrade", "ab1200000010"]).exit_code == 1


BANDCAMP_SEARCH_TASK = (
    "INSERT INTO ops.tasks (id, source, kind, target, params, status, started_at, counters)"
    " VALUES ('00000000-0000-0000-0000-000000000002', 'bandcamp', '{kind}', 'x', '{{}}',"
    " 'succeeded', now(), '{{}}')"
)


@pytest.mark.parametrize("kind", ["artist", "label"])
def test_a_reset_passes_with_a_bandcamp_search_task(
    scratch: str, reset: Callable[..., str], kind: str
) -> None:
    command.upgrade(alembic_config(scratch), "head")
    sql(scratch, BANDCAMP_SEARCH_TASK.format(kind=kind))

    reset()

    assert sql(scratch, "SELECT count(*) FROM ops.tasks") == [(0,)]


def test_a_failed_upgrade_loses_nothing_and_the_next_reset_restores(
    scratch: str, reset: Callable[..., str], monkeypatch: pytest.MonkeyPatch
) -> None:
    command.upgrade(alembic_config(scratch), "head")
    sql(scratch, TOKEN.format(schema="spotify"), DECISION.format(key="a", decision="confirm"))

    def broken(*_: object) -> None:
        raise RuntimeError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(command, "upgrade", broken)
        output = reset(code=1)
        assert "db_reset_stash" in output
        assert "run `db reset` again" in output
        # Failing twice does not empty the copy.
        reset(code=1)
    assert sql(scratch, "SELECT right_key FROM db_reset_stash.match_decisions") == [("a",)]

    assert "Kept 1 match decision(s)" in reset()

    assert decisions(scratch) == [KEPT_DECISION]
    assert logins(scratch) == [KEPT_LOGIN]
    assert not has_stash(scratch)


def test_what_was_decided_later_wins_over_the_copy(scratch: str, reset: Callable[..., str]) -> None:
    command.upgrade(alembic_config(scratch), "head")
    sql(
        scratch,
        DECISION.format(key="a", decision="reject"),
        "CREATE SCHEMA db_reset_stash",
        "CREATE TABLE db_reset_stash.match_decisions"
        " (LIKE catalog.match_decisions INCLUDING INDEXES)",
        "INSERT INTO db_reset_stash.match_decisions TABLE catalog.match_decisions",
        "UPDATE catalog.match_decisions SET decision = 'confirm'",
    )

    reset()

    assert decisions(scratch) == [KEPT_DECISION]


@pytest.mark.parametrize("revision", ["ab1200000004", "head"])
def test_a_failed_downgrade_leaves_everything_and_no_copy(
    scratch: str, reset: Callable[..., str], monkeypatch: pytest.MonkeyPatch, revision: str
) -> None:
    command.upgrade(alembic_config(scratch), revision)
    schema = "public" if revision != "head" else "spotify"
    sql(scratch, TOKEN.format(schema=schema))

    def broken(*_: object) -> None:
        raise RuntimeError("connection lost")

    monkeypatch.setattr(command, "downgrade", broken)

    assert "before dropping anything" in reset(code=1)

    assert sql(scratch, f"SELECT client_id FROM {schema}.oauth_tokens") == [("client",)]  # noqa: S608
    assert not has_stash(scratch)
