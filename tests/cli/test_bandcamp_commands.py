"""The `bandcamp` command group: options reach the use case, output is counters and ids."""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from uuid import UUID

import pytest
from typer.testing import CliRunner

from spotify_scraper.app.scrape_bandcamp import (
    BandcampAccountRequest,
    BandcampReleaseRequest,
    BandcampReport,
)
from spotify_scraper.app.stop import NO_LIMITS, RunLimits, StopController, StopReason
from spotify_scraper.cli.app import app
from spotify_scraper.core.container import BandcampContext
from spotify_scraper.core.settings import Settings
from spotify_scraper.domain.bandcamp import BandcampItemType
from spotify_scraper.domain.bandcamp_ports import BandcampUnitOfWork
from spotify_scraper.domain.models import TaskStatus
from tests.app.fakes_bandcamp import FakeBandcamp
from tests.conftest import make_settings


class Seen:
    account: BandcampAccountRequest | None = None
    release: BandcampReleaseRequest | None = None
    limits: RunLimits = NO_LIMITS
    report: BandcampReport


def no_database(task_id: UUID | None = None) -> BandcampUnitOfWork:  # noqa: ARG001
    raise AssertionError("no database in this test")


@pytest.fixture
def seen() -> Seen:
    seen = Seen()
    seen.report = BandcampReport(
        "account",
        "https://label.example.com",
        TaskStatus.succeeded,
        account_id=100,
        counters={"releases_fetched": 3, "releases_gone": 1},
        requests=9,
    )
    return seen


@pytest.fixture(autouse=True)
def patched(monkeypatch: pytest.MonkeyPatch, seen: Seen) -> Settings:
    settings = make_settings()
    world = FakeBandcamp()

    @asynccontextmanager
    async def fake_context(
        _: Settings, *, limits: RunLimits = NO_LIMITS
    ) -> AsyncIterator[BandcampContext]:
        seen.limits = limits
        yield BandcampContext(
            settings=settings,
            fetcher=world,
            parser=world,
            uow_factory=no_database,
            stop=StopController(limits),
        )

    class FakeUseCase:
        def __init__(self, *_: object, **__: object) -> None:
            pass

        async def execute_account(self, request: BandcampAccountRequest) -> BandcampReport:
            seen.account = request
            return seen.report

        async def execute_release(self, request: BandcampReleaseRequest) -> BandcampReport:
            seen.release = request
            return seen.report

    monkeypatch.setattr("spotify_scraper.cli.runner.bandcamp_context", fake_context)
    monkeypatch.setattr("spotify_scraper.cli.commands.bandcamp.ScrapeBandcampUseCase", FakeUseCase)
    return settings


def test_account_defaults(runner: CliRunner, seen: Seen) -> None:
    result = runner.invoke(app, ["bandcamp", "account", "https://label.example.com"])

    assert result.exit_code == 0
    assert seen.account is not None
    assert seen.account.url == "https://label.example.com"
    assert not seen.account.force
    assert seen.limits == RunLimits()


def test_account_options_reach_the_request_and_the_budget(runner: CliRunner, seen: Seen) -> None:
    result = runner.invoke(
        app,
        [
            "bandcamp",
            "account",
            "https://label.example.com",
            "--force",
            "--max-requests",
            "5",
            "--max-releases",
            "2",
        ],
    )

    assert result.exit_code == 0
    assert seen.account is not None
    assert seen.account.force
    assert seen.limits == RunLimits(max_units=2, max_requests=5)


def test_release_command_passes_the_url(runner: CliRunner, seen: Seen) -> None:
    seen.report = replace(
        seen.report, kind="release", item_type=BandcampItemType.album, release_id=5
    )

    result = runner.invoke(app, ["bandcamp", "release", "https://label.example.com/album/x"])

    assert result.exit_code == 0
    assert seen.release is not None
    assert seen.release.url == "https://label.example.com/album/x"
    assert "album 5" in result.output


def test_raw_payload_setting_flows_into_the_request(
    runner: CliRunner, seen: Seen, patched: Settings
) -> None:
    patched.bandcamp.store_raw_payloads = False

    runner.invoke(app, ["bandcamp", "account", "https://label.example.com"])

    assert seen.account is not None
    assert not seen.account.store_raw_payloads


def test_output_is_counters_and_ids(runner: CliRunner) -> None:
    result = runner.invoke(app, ["bandcamp", "account", "https://label.example.com"])

    assert "releases_fetched" in result.output
    assert "bandcamp account 100" in result.output


def test_json_output(runner: CliRunner) -> None:
    result = runner.invoke(
        app, ["--output-format", "json", "bandcamp", "account", "https://label.example.com"]
    )

    payload = json.loads(result.output)
    assert payload["counters"] == {"releases_fetched": 3, "releases_gone": 1}
    assert payload["account_id"] == 100
    assert payload["status"] == "succeeded"


def test_a_stopped_run_exits_zero_and_says_why(runner: CliRunner, seen: Seen) -> None:
    seen.report = replace(seen.report, status=TaskStatus.partial, stop_reason=StopReason.budget)

    result = runner.invoke(app, ["bandcamp", "account", "https://label.example.com"])

    assert result.exit_code == 0
    assert "budget" in result.output


def test_a_failed_run_exits_one(runner: CliRunner, seen: Seen) -> None:
    seen.report = replace(seen.report, status=TaskStatus.failed, error="boom")

    result = runner.invoke(app, ["bandcamp", "account", "https://label.example.com"])

    assert result.exit_code == 1
    assert "boom" in result.output
