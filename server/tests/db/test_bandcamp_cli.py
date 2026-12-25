"""The real `bandcamp` commands against a throwaway database and mocked pages."""

import asyncio
import json
from collections.abc import Iterator
from html import escape
from typing import Any

import httpx
import pytest
import respx
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import create_async_engine
from typer.testing import CliRunner

from tests.conftest import (
    make_settings,
)
from uyecat_tests.bandcamp.conftest import (
    load,
)
from uyecat_tests.helpers import (
    make_bandcamp_settings,
)
from uyemanager.cli.app import (
    app,
)
from uyemanager.core.settings import (
    DbSettings,
    Settings,
)
from uyemanager.infra.db.models import (
    Base,
)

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


async def _query(dsn: str, sql: str) -> list[tuple[Any, ...]]:
    engine = create_async_engine(dsn)
    try:
        async with engine.connect() as connection:
            return [tuple(row) for row in await connection.execute(text(sql))]
    finally:
        await engine.dispose()


def _attribute(value: object) -> str:
    return escape(json.dumps(value))


def _search_page(*hits: tuple[str, int, str, str], page_count: int = 1) -> str:
    """Build a results page of ``(type, id, heading, url)`` hits; releases are by Band."""
    items = "".join(
        f'<li class="searchresult data-search" '
        f'data-search="{_attribute({"type": kind, "id": hit_id})}"><div class="result-info">'
        f'<div class="itemtype">{"ARTIST" if kind == "b" else "ALBUM"}</div>'
        f'<div class="heading"><a href="{url}">{heading}</a></div>'
        f'<div class="subhead">{"London" if kind == "b" else "by Band"}</div>'
        f'<div class="itemurl">{url}</div></div></li>'
        for kind, hit_id, heading, url in hits
    )
    results = (
        f'<ul class="result-items">{items}</ul>'
        if items
        else '<div class="noresults-header">No matching results</div>'
    )
    pages = "".join(
        f'<li><a class="pagenum" href="?page={number}">{number}</a></li>'
        for number in range(1, page_count + 1)
    )
    return (
        f'<html><body><div class="results">{results}</div>'
        f'<ul class="pagelist">{pages}</ul></body></html>'
    )


def _release_page(release_id: int, title: str, seller_id: int) -> str:
    tralbum = {
        "item_type": "album",
        "id": release_id,
        "artist": "Band",
        "current": {"id": release_id, "title": title, "selling_band_id": seller_id},
    }
    return f'<html><body><div data-tralbum="{_attribute(tralbum)}"></div></body></html>'


_ACCOUNT_URL = "https://label.example.com"
_MUSIC_PAGE = (
    f'<html><body><div data-band="{_attribute({"id": 100, "name": "Band"})}"></div>'
    '<ol><li data-item-id="album-5" data-band-id="100">'
    '<a href="/album/five"><p class="title">Five</p></a></li></ol></body></html>'
)
_CHALLENGE_PAGE = "<html><head><title>Client Challenge</title></head><body></body></html>"


def _artist_site(request: httpx.Request, *, challenged: bool = False) -> httpx.Response:
    """Band's account, what search says about it, and releases sold by others."""
    host, path = request.url.host, request.url.path
    if host == "bandcamp.com":
        kind = request.url.params["item_type"]
        if kind == "b":
            body = _search_page(("b", 100, "Band", _ACCOUNT_URL))
        elif challenged:
            body = _CHALLENGE_PAGE
        elif kind == "t":
            body = _search_page()
        elif "page" not in request.url.params:
            body = _search_page(("a", 5, "Five", f"{_ACCOUNT_URL}/album/five"), page_count=2)
        else:
            body = _search_page(
                ("a", 7, "Seven", "https://other.example.org/album/seven"),
                ("a", 8, "Eight", "https://unknown.example.net/album/eight"),
                page_count=2,
            )
        return httpx.Response(200, text=body)
    pages = {
        ("label.example.com", "/music"): _MUSIC_PAGE,
        ("label.example.com", "/album/five"): _release_page(5, "Five", 100),
        ("other.example.org", "/album/seven"): _release_page(7, "Seven", 300),
    }
    page = pages.get((host, path))
    return httpx.Response(404) if page is None else httpx.Response(200, text=page)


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
    monkeypatch.setattr("uyemanager.cli.runner.get_settings", lambda: patched)
    return migrated_database


@pytest.fixture
def pages() -> Iterator[None]:
    def respond(request: httpx.Request) -> httpx.Response:
        path = request.url.path.rstrip("/") or "/"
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
    before = asyncio.run(_row_counts(database))

    result = runner.invoke(app, ["bandcamp", "account", "not a url"])

    assert result.exit_code == 1
    assert "absolute http(s) URL" in " ".join(result.output.split())
    assert before["ops.tasks"] == 0
    assert asyncio.run(_row_counts(database)) == before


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
    respx.get("https://label.example.com/music").mock(return_value=httpx.Response(403))

    result = runner.invoke(app, ["bandcamp", "account", "https://label.example.com"])

    assert result.exit_code == 1
    assert "refused access" in " ".join(result.output.split())
    counts = asyncio.run(_row_counts(database))
    assert counts["ops.tasks"] == 1
    assert counts["bandcamp.accounts"] == 0


def test_artist_collects_the_account_and_releases_sold_by_others(
    runner: CliRunner, database: str
) -> None:
    with respx.mock() as mock:
        mock.route().mock(side_effect=_artist_site)
        result = runner.invoke(app, ["--output-format", "json", "bandcamp", "artist", "Band"])
        requests = [call.request for call in mock.calls]

    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["status"] == "succeeded"
    assert payload["account_id"] == 100
    assert payload["counters"]["releases_gone"] == 1
    assert payload["counters"]["external_releases"] == 1
    assert asyncio.run(
        _query(database, "SELECT id, account_id, is_stub FROM bandcamp.releases ORDER BY id")
    ) == [(5, 100, False), (7, 300, False)]
    searches = [request for request in requests if request.url.host == "bandcamp.com"]
    assert [
        (request.url.params["item_type"], request.url.params.get("page")) for request in searches
    ] == [("b", None), ("a", None), ("a", "2"), ("t", None)]
    assert all("identity=" in request.headers.get("cookie", "") for request in searches)
    assert [request.url.path for request in requests].count("/music") == 1


def test_a_challenge_instead_of_search_results_fails_and_saves_no_search(
    runner: CliRunner, database: str
) -> None:
    with respx.mock() as mock:
        mock.route().mock(side_effect=lambda request: _artist_site(request, challenged=True))
        result = runner.invoke(app, ["bandcamp", "artist", "Band"])

    assert result.exit_code == 1, result.output
    ((status, params),) = asyncio.run(_query(database, "SELECT status, params FROM ops.tasks"))
    assert status == "failed"
    assert params["resolved_account_id"] == 100
    assert "artist_releases" not in params
    assert asyncio.run(_release_keys(database)) == [("album", 5, False, False)]
