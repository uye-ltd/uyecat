"""The `discogs` command group: options reach the use case, output is counters and ids."""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from uuid import UUID, uuid4

import pytest
from rich.console import Console
from typer.testing import CliRunner

from tests.app.fakes_discogs import (
    FakeDiscogsGateway,
)
from tests.conftest import (
    make_settings,
)
from uyecat.app.scrape_discogs import (
    DiscogsReport,
    DiscogsRequest,
)
from uyecat.app.stop import (
    NO_LIMITS,
    RunLimits,
    StopController,
    StopReason,
)
from uyecat.domain.discogs import (
    DiscogsSearchHit,
    DiscogsTarget,
)
from uyecat.domain.discogs_ports import (
    DiscogsUnitOfWork,
)
from uyecat.domain.errors import (
    ScraperError,
)
from uyecat.domain.models import (
    TaskStatus,
)
from uyecat.infra.discogs.gateway import (
    DiscogsPayloadReader,
)
from uyemanager.app.backfill import (
    BackfillReport,
)
from uyemanager.cli.app import (
    app,
)
from uyemanager.cli.presentation.discogs import (
    render_report,
)
from uyemanager.core.container import (
    DiscogsContext,
)
from uyemanager.core.settings import (
    Settings,
)

SECRET_TITLE = "Some Stored Discogs Title"


class Seen:
    request: DiscogsRequest | None = None
    limits: RunLimits = NO_LIMITS
    needs_token: bool = True
    dry_run: bool = False
    report: DiscogsReport


def no_database(task_id: UUID | None = None) -> DiscogsUnitOfWork:  # noqa: ARG001
    raise AssertionError("no database in this test")


@pytest.fixture
def seen() -> Seen:
    seen = Seen()
    seen.report = DiscogsReport(
        DiscogsTarget.artist,
        1,
        TaskStatus.succeeded,
        counters={"releases_fetched": 3, "masters_gone": 1},
        requests=9,
    )
    return seen


@pytest.fixture
def gateway() -> FakeDiscogsGateway:
    return FakeDiscogsGateway(
        search_hits=[
            DiscogsSearchHit(id=45, kind=DiscogsTarget.artist, title="Aphex Twin", year="1991"),
            DiscogsSearchHit(id=9, kind=DiscogsTarget.label, title="Warp"),
        ]
    )


@pytest.fixture(autouse=True)
def patched(monkeypatch: pytest.MonkeyPatch, gateway: FakeDiscogsGateway, seen: Seen) -> Settings:
    settings = make_settings()

    @asynccontextmanager
    async def fake_context(
        _: Settings, *, limits: RunLimits = NO_LIMITS, needs_token: bool = True
    ) -> AsyncIterator[DiscogsContext]:
        seen.limits = limits
        seen.needs_token = needs_token
        yield DiscogsContext(
            settings=settings,
            gateway=gateway,
            uow_factory=no_database,
            decoder=DiscogsPayloadReader(),
            stop=StopController(limits),
        )

    class FakeUseCase:
        def __init__(self, *_: object, **__: object) -> None:
            pass

        async def execute(self, request: DiscogsRequest) -> DiscogsReport:
            seen.request = request
            return seen.report

    class FakeBackfill:
        def __init__(self, *_: object, **__: object) -> None:
            pass

        async def execute(self, *, dry_run: bool = False) -> BackfillReport:
            seen.dry_run = dry_run
            return BackfillReport(2, 1, {"releases": 1}, dry_run)

    monkeypatch.setattr("uyemanager.cli.runner.discogs_context", fake_context)
    monkeypatch.setattr("uyemanager.cli.commands.backfill.DiscogsBackfillUseCase", FakeBackfill)
    monkeypatch.setattr("uyemanager.cli.commands.discogs.ScrapeDiscogsUseCase", FakeUseCase)
    return settings


def test_artist_defaults_to_main_role_only(runner: CliRunner, seen: Seen) -> None:
    result = runner.invoke(app, ["discogs", "artist", "45"])

    assert result.exit_code == 0
    assert seen.request is not None
    assert (seen.request.target_type, seen.request.target_id) == (DiscogsTarget.artist, 45)
    assert not seen.request.all_roles
    assert not seen.request.force
    assert not seen.request.refresh
    assert seen.limits == RunLimits()


def test_artist_options_reach_the_request_and_the_budget(runner: CliRunner, seen: Seen) -> None:
    result = runner.invoke(
        app,
        [
            "discogs",
            "artist",
            "45",
            "--all-roles",
            "--force",
            "--refresh",
            "--max-requests",
            "5",
            "--max-releases",
            "2",
        ],
    )

    assert result.exit_code == 0
    assert seen.request is not None
    assert seen.request.all_roles
    assert seen.request.force
    assert seen.request.refresh
    assert seen.limits == RunLimits(max_units=2, max_requests=5)


def test_label_collects_every_listed_item(runner: CliRunner, seen: Seen) -> None:
    seen.report = replace(seen.report, target_type=DiscogsTarget.label, target_id=9)

    result = runner.invoke(app, ["discogs", "label", "9", "--refresh"])

    assert result.exit_code == 0
    assert seen.request is not None
    assert seen.request.target_type is DiscogsTarget.label
    assert seen.request.refresh
    assert "label 9" in result.output


def test_raw_payload_setting_flows_into_the_request(
    runner: CliRunner, seen: Seen, patched: Settings
) -> None:
    patched.discogs.store_raw_payloads = False

    runner.invoke(app, ["discogs", "artist", "45"])

    assert seen.request is not None
    assert not seen.request.store_raw_payloads


def test_output_is_counters_and_ids_only(runner: CliRunner) -> None:
    result = runner.invoke(app, ["discogs", "artist", "1"])

    assert "releases_fetched" in result.output
    assert "artist 1" in result.output
    assert SECRET_TITLE not in result.output


def test_json_output(runner: CliRunner) -> None:
    result = runner.invoke(app, ["--output-format", "json", "discogs", "artist", "1"])

    payload = json.loads(result.output)
    assert payload["counters"] == {"masters_gone": 1, "releases_fetched": 3}
    assert payload["requests"] == 9
    assert payload["status"] == "succeeded"


def test_a_stopped_run_exits_zero_and_says_why(runner: CliRunner, seen: Seen) -> None:
    seen.report = replace(
        seen.report, status=TaskStatus.partial, stop_reason=StopReason.budget, task_id=uuid4()
    )

    result = runner.invoke(app, ["discogs", "artist", "1"])

    assert result.exit_code == 0
    assert "budget" in result.output


def test_a_stopped_run_is_continued_through_its_task(
    seen: Seen, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Running a --force or --refresh command again would start it over."""
    console = Console(width=300, record=True)
    monkeypatch.setattr("uyemanager.cli.presentation.discogs.console", console)
    task_id = uuid4()
    stopped = replace(seen.report, status=TaskStatus.partial, task_id=task_id)

    for reason in StopReason:
        render_report(replace(stopped, stop_reason=reason))
        output = console.export_text()
        assert f"task resume {task_id}" in output
        assert "re-run" not in output
        assert "Spotify" not in output


def test_a_failed_run_exits_one(runner: CliRunner, seen: Seen) -> None:
    seen.report = replace(seen.report, status=TaskStatus.failed, error="boom")

    result = runner.invoke(app, ["discogs", "artist", "1"])

    assert result.exit_code == 1
    assert "boom" in result.output


def test_search_artist_prints_live_hits(runner: CliRunner, gateway: FakeDiscogsGateway) -> None:
    result = runner.invoke(app, ["discogs", "search", "artist", "aphex"])

    assert result.exit_code == 0
    assert "Aphex Twin" in result.output
    assert "Warp" not in result.output
    assert gateway.calls == ["search:artist:aphex"]


def test_search_label_in_json(runner: CliRunner) -> None:
    result = runner.invoke(app, ["--output-format", "json", "discogs", "search", "label", "warp"])

    assert json.loads(result.output) == [
        {"id": 9, "kind": "label", "title": "Warp", "year": "", "country": ""}
    ]


def test_a_gateway_error_exits_one(runner: CliRunner, gateway: FakeDiscogsGateway) -> None:
    gateway.failures["search:artist:x"] = ScraperError("needs a token")

    result = runner.invoke(app, ["discogs", "search", "artist", "x"])

    assert result.exit_code == 1
    assert "needs a token" in result.output


def test_backfill_replays_discogs_responses_without_a_token(runner: CliRunner, seen: Seen) -> None:
    result = runner.invoke(app, ["backfill", "--source", "discogs", "--dry-run"])

    assert result.exit_code == 0, result.output
    assert not seen.needs_token
    assert seen.dry_run
    assert "releases" in result.output


def test_backfill_of_discogs_takes_no_endpoint(runner: CliRunner) -> None:
    result = runner.invoke(app, ["backfill", "--source", "discogs", "--endpoint", "/releases/1"])

    assert result.exit_code == 2
