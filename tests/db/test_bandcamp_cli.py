"""The real `bandcamp` commands, placeholders and all, against a throwaway database.

With no implementation plugged in a command must exit 1 with the explanation, send no HTTP
request and leave every table empty.
"""

import asyncio

import httpx
import pytest
import respx
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import create_async_engine
from typer.testing import CliRunner

from spotify_scraper.cli.app import app
from spotify_scraper.core.settings import DbSettings, Settings
from spotify_scraper.infra.bandcamp.errors import NOT_IMPLEMENTED_MESSAGE
from spotify_scraper.infra.db.models import Base
from tests.conftest import make_settings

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
        bandcamp=settings.bandcamp,
    )
    monkeypatch.setattr("spotify_scraper.cli.runner.get_settings", lambda: patched)

    def refuse(*_: object, **__: object) -> None:
        raise AssertionError("a Bandcamp command tried to send an HTTP request")

    monkeypatch.setattr(httpx.AsyncClient, "send", refuse)
    monkeypatch.setattr(httpx.Client, "send", refuse)
    return migrated_database


@respx.mock
@pytest.mark.parametrize(
    "arguments",
    [
        ["bandcamp", "account", "https://label.example.com"],
        ["bandcamp", "account", "https://label.example.com", "--force"],
        ["bandcamp", "release", "https://label.example.com/album/x"],
    ],
)
def test_placeholder_commands_exit_one_and_write_nothing(
    runner: CliRunner, database: str, arguments: list[str]
) -> None:
    result = runner.invoke(app, arguments)

    assert result.exit_code == 1
    # The table wraps the message at the terminal width; compare without its borders.
    flat = " ".join(result.output.replace("│", " ").split())
    assert "awaits Bandcamp's permission" in flat
    assert "BandcampFetcher" in flat
    assert len(respx.calls) == 0
    counts = asyncio.run(_row_counts(database))
    assert {name: n for name, n in counts.items() if n} == {}


def test_the_message_names_where_to_plug_an_implementation_in() -> None:
    assert "infra.bandcamp.factory.open_bandcamp" in NOT_IMPLEMENTED_MESSAGE
    assert "docs/bandcamp.md" in NOT_IMPLEMENTED_MESSAGE


def test_json_output_reports_the_failure_too(runner: CliRunner, database: str) -> None:
    result = runner.invoke(
        app, ["--output-format", "json", "bandcamp", "account", "https://label.example.com"]
    )

    assert result.exit_code == 1
    assert '"status": "failed"' in result.output
    assert asyncio.run(_row_counts(database))["bandcamp.accounts"] == 0
