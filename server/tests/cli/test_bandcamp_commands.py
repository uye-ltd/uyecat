"""The `bandcamp` command group: options reach the use case, output is counters and ids."""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from uuid import UUID

import pytest
from typer.testing import CliRunner

from tests.app.fakes_bandcamp import (
    FakeBandcamp,
)
from tests.conftest import (
    make_settings,
)
from uyecat.app.scrape_bandcamp import (
    BandcampAccountRequest,
    BandcampArtistRequest,
    BandcampLabelRequest,
    BandcampReleaseRequest,
    BandcampReport,
)
from uyecat.app.stop import (
    NO_LIMITS,
    RunLimits,
    StopController,
    StopReason,
)
from uyecat.domain.bandcamp import (
    BandcampEntityType,
    BandcampItemType,
    BandcampSearchHit,
)
from uyecat.domain.bandcamp_ports import (
    BandcampUnitOfWork,
)
from uyecat.domain.models import (
    TaskStatus,
)
from uyemanager.cli.app import (
    app,
)
from uyemanager.core.container import (
    BandcampContext,
)
from uyemanager.core.settings import (
    Settings,
)


class Seen:
    account: BandcampAccountRequest | None = None
    release: BandcampReleaseRequest | None = None
    artist: BandcampArtistRequest | None = None
    label: BandcampLabelRequest | None = None
    search_hits: list[BandcampSearchHit] | None = None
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

        async def execute_artist(self, request: BandcampArtistRequest) -> BandcampReport:
            seen.artist = request
            return seen.report

        async def execute_label(self, request: BandcampLabelRequest) -> BandcampReport:
            seen.label = request
            return seen.report

        async def search_accounts(
            self, name: str, *, limit: int | None = None
        ) -> tuple[BandcampSearchHit, ...]:
            del name, limit
            return tuple(seen.search_hits or [])

    monkeypatch.setattr("uyemanager.cli.runner.bandcamp_context", fake_context)
    monkeypatch.setattr("uyemanager.cli.commands.bandcamp.ScrapeBandcampUseCase", FakeUseCase)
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
            "--refresh",
            "--max-requests",
            "5",
            "--max-releases",
            "2",
        ],
    )

    assert result.exit_code == 0
    assert seen.account is not None
    assert seen.account.force
    assert seen.account.refresh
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
    assert payload["search_capped"] is False


def test_json_output_marks_a_capped_search(runner: CliRunner, seen: Seen) -> None:
    seen.report = replace(seen.report, search_capped=True)

    result = runner.invoke(
        app, ["--output-format", "json", "bandcamp", "account", "https://label.example.com"]
    )

    assert json.loads(result.output)["search_capped"] is True


def test_a_capped_search_is_shown_with_a_hint(runner: CliRunner, seen: Seen) -> None:
    seen.report = replace(seen.report, search_capped=True)

    result = runner.invoke(app, ["bandcamp", "account", "https://label.example.com"])

    output = _text(result.output)
    assert "search_capped yes" in output
    assert "100 albums" in output
    assert "500 tracks" in output
    assert "--with-features" not in output
    assert "--account-url" in output


def test_a_stopped_run_exits_zero_and_says_why(runner: CliRunner, seen: Seen) -> None:
    seen.report = replace(
        seen.report, status=TaskStatus.partial, stop_reason=StopReason.budget, task_id=UUID(int=1)
    )

    result = runner.invoke(app, ["bandcamp", "account", "https://label.example.com"])

    assert result.exit_code == 0
    assert "budget" in result.output


def _text(output: str) -> str:
    """Return the table's words without its borders and line breaks."""
    return " ".join(output.replace("\u2502", " ").split())


@pytest.mark.parametrize(
    ("reason", "hint"),
    [
        (StopReason.interrupted, "stopped on request"),
        (StopReason.quota, "Bandcamp asked for a longer wait than this run allows"),
        (StopReason.budget, "run budget spent"),
    ],
)
def test_a_stopped_run_says_to_resume_its_task(
    runner: CliRunner, seen: Seen, reason: StopReason, hint: str
) -> None:
    task_id = UUID(int=7)
    seen.report = replace(
        seen.report, status=TaskStatus.partial, stop_reason=reason, task_id=task_id
    )

    result = runner.invoke(app, ["bandcamp", "account", "https://label.example.com"])

    output = _text(result.output)
    assert hint in output
    assert f"uyecat task resume {task_id}" in output
    assert "re-run" not in output
    assert "Spotify" not in output


def test_failed_and_skipped_releases_are_shown(runner: CliRunner, seen: Seen) -> None:
    seen.report = replace(
        seen.report,
        attempt_counters={"releases_fetched": 3, "releases_failed": 2, "releases_skipped": 4},
    )

    result = runner.invoke(app, ["bandcamp", "account", "https://label.example.com"])

    output = _text(result.output)
    assert "releases_failed 2" in output
    assert "releases_skipped 4" in output
    assert output.count("releases_fetched") == 1


def test_a_failed_run_exits_one(runner: CliRunner, seen: Seen) -> None:
    seen.report = replace(seen.report, status=TaskStatus.failed, error="boom")

    result = runner.invoke(app, ["bandcamp", "account", "https://label.example.com"])

    assert result.exit_code == 1
    assert "boom" in result.output


def test_artist_command_passes_name_options_and_budget(runner: CliRunner, seen: Seen) -> None:
    seen.report = replace(seen.report, kind="artist", url="Benedict Drew", account_id=100)

    result = runner.invoke(
        app,
        [
            "bandcamp",
            "artist",
            "Benedict Drew",
            "--force",
            "--refresh",
            "--exact",
            "--account-url",
            "https://benedictdrew.bandcamp.com",
            "--account-id",
            "2101456831",
            "--strict",
            "--max-requests",
            "5",
            "--max-releases",
            "2",
        ],
    )

    assert result.exit_code == 0
    assert seen.artist is not None
    assert seen.artist.name == "Benedict Drew"
    assert seen.artist.force
    assert seen.artist.refresh
    assert seen.artist.exact
    assert seen.artist.account_url == "https://benedictdrew.bandcamp.com"
    assert seen.artist.account_id == 2101456831
    assert seen.artist.strict
    assert not seen.artist.with_features
    assert seen.limits == RunLimits(max_units=2, max_requests=5)
    assert "bandcamp artist" in result.output


def test_label_command_passes_name_and_options(runner: CliRunner, seen: Seen) -> None:
    seen.report = replace(seen.report, kind="label", url="AMPLIFY 2020", account_id=1274823136)

    result = runner.invoke(
        app,
        [
            "bandcamp",
            "label",
            "AMPLIFY 2020",
            "--refresh",
            "--exact",
            "--account-id",
            "1274823136",
            "--max-releases",
            "3",
        ],
    )

    assert result.exit_code == 0
    assert seen.label is not None
    assert seen.label.name == "AMPLIFY 2020"
    assert seen.label.refresh
    assert seen.label.exact
    assert seen.label.account_id == 1274823136
    assert seen.limits == RunLimits(max_units=3)
    assert "bandcamp label" in result.output


def test_search_command_prints_account_candidates_without_storing(
    runner: CliRunner, seen: Seen
) -> None:
    seen.search_hits = [
        BandcampSearchHit(
            BandcampEntityType.account,
            1274823136,
            "AMPLIFY 2020",
            "https://amplify2020.bandcamp.com",
            is_label=True,
            location="Antarctica",
        ),
        BandcampSearchHit(
            BandcampEntityType.account,
            2126898141,
            "Amplify",
            "https://amplify.bandcamp.com",
        ),
    ]

    result = runner.invoke(app, ["bandcamp", "search", "label", "amplify"])

    assert result.exit_code == 0
    assert "1274823136" in result.output
    assert "AMPLIFY 2020" in result.output
    assert "Bandcamp search" in result.output


def test_search_command_json_output(runner: CliRunner, seen: Seen) -> None:
    seen.search_hits = [
        BandcampSearchHit(
            BandcampEntityType.account,
            1,
            "One",
            "https://one.bandcamp.com",
            location="UK",
        )
    ]

    result = runner.invoke(app, ["--output-format", "json", "bandcamp", "search", "artist", "One"])

    payload = json.loads(result.output)
    assert payload == [
        {
            "kind": "account",
            "id": 1,
            "name": "One",
            "url": "https://one.bandcamp.com",
            "location": "UK",
            "is_label": False,
        }
    ]


def test_artist_rejects_strict_with_features_together(runner: CliRunner) -> None:
    result = runner.invoke(
        app,
        ["bandcamp", "artist", "Benedict Drew", "--strict", "--with-features"],
    )

    assert result.exit_code != 0
    assert "mutually exclusive" in result.output
