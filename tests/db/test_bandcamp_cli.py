"""The real `bandcamp` commands against a throwaway database and mocked pages."""

import asyncio
import json
from collections.abc import Iterator

import httpx
import pytest
import respx
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import create_async_engine
from typer.testing import CliRunner

from tests.bandcamp.conftest import load
from tests.conftest import make_bandcamp_settings, make_settings
from uyecat.cli.app import app
from uyecat.core.settings import DbSettings, Settings
from uyecat.infra.db.models import Base

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

TABLES = ", ".join(table.fullname for table in reversed(Base.metadata.sorted_tables))


async def _reset(dsn: str) -> None:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as connection:
            await connection.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
    finally:
        await engine.dispose()


async def _row_counts(dsn: str) -> dict[str, int]:
    engine = create_async_engine(dsn)
    try:
        async with engine.connect() as connection:
            return {
                table.fullname: (await connection.scalar(select(func.count()).select_from(table)))
                or 0
                for table in Base.metadata.sorted_tables
            }
    finally:
        await engine.dispose()


async def _release_keys(dsn: str) -> list[tuple[str, int, bool, bool]]:
    engine = create_async_engine(dsn)
    try:
        async with engine.connect() as connection:
            rows = await connection.execute(
                text(
                    "SELECT item_type, id, is_stub, gone_at IS NOT NULL "
                    "FROM bandcamp.releases ORDER BY item_type, id"
                )
            )
            return [tuple(row) for row in rows]
    finally:
        await engine.dispose()


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture
def database(migrated_database: str, monkeypatch: pytest.MonkeyPatch) -> str:
    asyncio.run(_reset(migrated_database))
    settings = make_settings()
    patched = Settings(
        api=settings.api,
        db=DbSettings(_env_file=None, url=migrated_database),  # type: ignore[call-arg]
        scrape=settings.scrape,
        discogs=settings.discogs,
        bandcamp=make_bandcamp_settings(requests_per_second=1000.0, timeout=5.0),
    )
    monkeypatch.setattr("uyecat.cli.runner.get_settings", lambda: patched)
    return migrated_database


@pytest.fixture
def pages() -> Iterator[None]:
    def respond(request: httpx.Request) -> httpx.Response:
        path = request.url.path.rstrip("/") or "/"
        if path == "/":
            return httpx.Response(200, text=load("account"))
        if path == "/music":
            return httpx.Response(200, text=load("listing"))
        if path == "/album/five":
            return httpx.Response(200, text=load("album"))
        if path == "/track/five":
            return httpx.Response(200, text=load("track"))
        return httpx.Response(404)

    with respx.mock(assert_all_called=False) as mock:
        mock.get(host="label.example.com").mock(side_effect=respond)
        yield


@pytest.mark.usefixtures("pages")
def test_account_collects_account_listing_and_releases(runner: CliRunner, database: str) -> None:
    result = runner.invoke(app, ["bandcamp", "account", "https://label.example.com"])

    assert result.exit_code == 0, result.output
    assert "releases_fetched" in result.output
    assert "bandcamp account 100" in result.output
    counts = asyncio.run(_row_counts(database))
    assert counts["bandcamp.accounts"] == 2
    assert counts["bandcamp.account_listings"] == 3
    assert counts["bandcamp.tracks"] == 3
    assert counts["bandcamp.raw_payloads"] == 3
    assert asyncio.run(_release_keys(database)) == [
        ("album", 5, False, False),
        ("album", 6, True, True),
        ("track", 5, False, False),
    ]


@pytest.mark.usefixtures("pages")
def test_release_command_reports_json_and_stores_one_release(
    runner: CliRunner, database: str
) -> None:
    result = runner.invoke(
        app,
        [
            "--output-format",
            "json",
            "bandcamp",
            "release",
            "https://label.example.com/album/five",
        ],
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["status"] == "succeeded"
    assert payload["item_type"] == "album"
    assert payload["release_id"] == 5
    assert payload["account_id"] == 100
    assert payload["requests"] == 1
    counts = asyncio.run(_row_counts(database))
    assert counts["bandcamp.accounts"] == 1
    assert counts["bandcamp.releases"] == 1
    assert counts["bandcamp.tracks"] == 2
    assert counts["ops.tasks"] == 1


def test_invalid_url_fails_before_a_task_or_request_is_made(
    runner: CliRunner, database: str
) -> None:
    result = runner.invoke(app, ["bandcamp", "account", "not a url"])

    assert result.exit_code == 1
    assert "absolute http(s) URL" in " ".join(result.output.split())
    counts = asyncio.run(_row_counts(database))
    assert {name: n for name, n in counts.items() if n} == {}


@pytest.mark.usefixtures("pages", "database")
def test_status_lists_stored_accounts_and_counts(runner: CliRunner) -> None:
    runner.invoke(app, ["bandcamp", "account", "https://label.example.com"])

    result = runner.invoke(app, ["bandcamp", "status", "--account", "label"])

    assert result.exit_code == 0, result.output
    assert "Bandcamp accounts" in result.output
    assert "Example Label" in result.output
    assert "complete" in result.output
    json_result = runner.invoke(
        app, ["--output-format", "json", "bandcamp", "status", "--account", "100"]
    )
    payload = json.loads(json_result.output)
    assert len(payload) == 1
    assert payload[0]["account_id"] == 100
    assert payload[0]["listed"] == 3
    assert payload[0]["fetched"] == 2
    assert payload[0]["gone"] == 1
    assert payload[0]["listing_completed"] is True


@respx.mock
def test_a_refused_account_is_a_failed_task_and_exits_one(runner: CliRunner, database: str) -> None:
    respx.get("https://label.example.com").mock(return_value=httpx.Response(403))

    result = runner.invoke(app, ["bandcamp", "account", "https://label.example.com"])

    assert result.exit_code == 1
    assert "refused access" in " ".join(result.output.split())
    counts = asyncio.run(_row_counts(database))
    assert counts["ops.tasks"] == 1
    assert counts["bandcamp.accounts"] == 0
