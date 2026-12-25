"""The `scrape label` command: the opt-in gate, the flags, and what it prints."""

import json

import pytest
from typer.testing import CliRunner

from tests.app.fakes import (
    FakeCatalogRepository,
)
from uyecat.domain.models import (
    SearchPage,
    TaskStatus,
)
from uyecat.infra.spotify.errors import (
    SpotifyUndocumentedError,
)
from uyecat_tests.factories import (
    ALBUM_ID,
    make_album,
    sid,
)
from uyecat_tests.fakes import (
    FakeGateway,
)
from uyemanager.cli.app import (
    app,
)
from uyemanager.core.settings import (
    Settings,
)

pytestmark = pytest.mark.usefixtures("context")

LABEL = "Warp"


@pytest.fixture(autouse=True)
def _opted_in(settings: Settings) -> None:
    """Most tests are about the command, not the gate, so let it through."""
    settings.api.allow_undocumented = True


def offer(gateway: FakeGateway, *album_ids: str) -> None:
    gateway.label_hits[LABEL] = [SearchPage(source_ids=tuple(sid(v) for v in album_ids))]


# --- the opt-in gate --------------------------------------------------------


def test_it_refuses_without_the_opt_in_and_names_the_switch(
    runner: CliRunner, repository: FakeCatalogRepository, settings: Settings
) -> None:
    settings.api.allow_undocumented = False

    result = runner.invoke(app, ["scrape", "label", LABEL])

    assert result.exit_code == 1
    assert "ALLOW_UNDOCUMENTED" in result.output
    # A configuration choice is not a failed scrape, so it leaves no task behind.
    assert repository.tasks == []


def test_the_gateways_own_refusal_still_reaches_the_operator(
    runner: CliRunner, gateway: FakeGateway
) -> None:
    """Defence in depth: the boundary guards it even when the pre-check is satisfied."""
    gateway.label_search_failure = SpotifyUndocumentedError("nope, ALLOW_UNDOCUMENTED")

    result = runner.invoke(app, ["scrape", "label", LABEL])

    assert result.exit_code == 1
    assert "ALLOW_UNDOCUMENTED" in result.output


# --- running ----------------------------------------------------------------


def test_a_confirmed_album_is_reported(
    runner: CliRunner, gateway: FakeGateway, repository: FakeCatalogRepository
) -> None:
    gateway.albums = {ALBUM_ID: make_album(label="Warp Records")}
    offer(gateway, ALBUM_ID)

    result = runner.invoke(app, ["--output-format", "json", "scrape", "label", LABEL])

    report = json.loads(result.output)
    assert result.exit_code == 0
    assert report["counters"]["confirmed"] == 1
    assert report["label"] == LABEL
    assert repository.tasks[0].status is TaskStatus.succeeded


def test_a_dry_run_without_batches_prices_albums_one_by_one(
    runner: CliRunner, gateway: FakeGateway, settings: Settings
) -> None:
    settings.api.allow_deprecated = False
    offer(gateway, *(f"album-{i}" for i in range(20)))

    result = runner.invoke(
        app,
        ["--output-format", "json", "scrape", "label", LABEL, "--dry-run", "--no-full-tracks"],
    )

    assert json.loads(result.output)["estimated_requests"] == 2 + 20


def test_a_dry_run_prints_the_estimate(runner: CliRunner, gateway: FakeGateway) -> None:
    gateway.albums = {ALBUM_ID: make_album(label="Warp")}
    offer(gateway, ALBUM_ID)

    result = runner.invoke(app, ["scrape", "label", LABEL, "--dry-run"])

    assert result.exit_code == 0
    assert "dry run" in result.output
    assert "estimated requests" in result.output
    # Two searches (the hits and the empty page) and one for the album.
    assert "~3" in result.output


def test_exact_reaches_the_use_case(runner: CliRunner, gateway: FakeGateway) -> None:
    gateway.albums = {ALBUM_ID: make_album(label="Warp Records")}
    offer(gateway, ALBUM_ID)

    result = runner.invoke(app, ["--output-format", "json", "scrape", "label", LABEL, "--exact"])

    assert json.loads(result.output)["counters"]["rejected"] == 1


def test_a_year_span_reaches_the_search(runner: CliRunner, gateway: FakeGateway) -> None:
    runner.invoke(app, ["scrape", "label", LABEL, "--year", "1990-1999"])

    assert gateway.label_searches == [(LABEL, (1990, 1999))]


def test_a_single_year_reaches_the_search(runner: CliRunner, gateway: FakeGateway) -> None:
    runner.invoke(app, ["scrape", "label", LABEL, "--year", "1994"])

    assert gateway.label_searches == [(LABEL, (1994, 1994))]


@pytest.mark.parametrize("value", ["nineties", "1999-1990", "1990-"])
def test_a_malformed_year_is_rejected(runner: CliRunner, value: str) -> None:
    result = runner.invoke(app, ["scrape", "label", LABEL, "--year", value])

    assert result.exit_code != 0


def test_a_budget_stops_the_run_without_failing_it(
    runner: CliRunner, gateway: FakeGateway, repository: FakeCatalogRepository
) -> None:
    gateway.albums = {ALBUM_ID: make_album(label="Warp")}
    offer(gateway, ALBUM_ID)

    result = runner.invoke(app, ["scrape", "label", LABEL, "--max-albums", "1"])

    assert result.exit_code == 0
    assert repository.tasks[0].status in {TaskStatus.succeeded, TaskStatus.partial}
