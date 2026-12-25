from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import typer
from typer.testing import CliRunner

from tests.app.fakes import (
    FakeResetStash,
)
from uyecat.infra.spotify.user_auth import (
    UserToken,
)
from uyecat_tests.fakes import (
    FakeTokenStore,
)
from uyemanager.cli.app import (
    app,
)
from uyemanager.cli.commands import (
    db as db_command,
)

# `db reset` reads and restores logins through the app context, so it must be the fake one.
pytestmark = pytest.mark.usefixtures("context")


class RecordingAlembic:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []

    def upgrade(self, _config: object, revision: str) -> None:
        self.calls.append(("upgrade", revision))

    def downgrade(self, _config: object, revision: str) -> None:
        self.calls.append(("downgrade", revision))

    def current(self, _config: object, verbose: bool = False) -> None:
        self.calls.append(("current", verbose))


@pytest.fixture
def alembic(monkeypatch: pytest.MonkeyPatch) -> RecordingAlembic:
    recorder = RecordingAlembic()
    monkeypatch.setattr(db_command, "command", recorder)
    return recorder


def test_upgrade_defaults_to_head(runner: CliRunner, alembic: RecordingAlembic) -> None:
    result = runner.invoke(app, ["db", "upgrade"])

    assert result.exit_code == 0
    assert alembic.calls == [("upgrade", "head")]


def test_upgrade_accepts_a_revision(runner: CliRunner, alembic: RecordingAlembic) -> None:
    runner.invoke(app, ["db", "upgrade", "--revision", "856616576964"])

    assert alembic.calls == [("upgrade", "856616576964")]


def test_downgrade_requires_a_revision(runner: CliRunner, alembic: RecordingAlembic) -> None:
    assert runner.invoke(app, ["db", "downgrade"]).exit_code != 0
    assert alembic.calls == []


def test_downgrade_passes_the_revision_through(
    runner: CliRunner, alembic: RecordingAlembic
) -> None:
    runner.invoke(app, ["db", "downgrade", "base"])

    assert alembic.calls == [("downgrade", "base")]


def test_a_relative_revision_needs_the_argument_separator(
    runner: CliRunner, alembic: RecordingAlembic
) -> None:
    runner.invoke(app, ["db", "downgrade", "--", "-1"])

    assert alembic.calls == [("downgrade", "-1")]


def test_current_is_verbose(runner: CliRunner, alembic: RecordingAlembic) -> None:
    runner.invoke(app, ["db", "current"])

    assert alembic.calls == [("current", True)]


def test_reset_asks_before_dropping_anything(runner: CliRunner, alembic: RecordingAlembic) -> None:
    result = runner.invoke(app, ["db", "reset"], input="n\n")

    assert result.exit_code != 0
    assert alembic.calls == []


def test_the_reset_prompt_names_what_is_lost_and_what_is_kept(
    runner: CliRunner, alembic: RecordingAlembic, reset_stash: FakeResetStash
) -> None:
    result = runner.invoke(app, ["db", "reset"], input="n\n")

    prompt = " ".join(result.output.split())
    for word in ("Spotify", "Discogs", "Bandcamp", "catalog", "login", "match decisions"):
        assert word in prompt
    assert alembic.calls == []
    assert reset_stash.calls == []


@pytest.mark.usefixtures("alembic")
def test_reset_carries_match_decisions_across(
    runner: CliRunner, reset_stash: FakeResetStash
) -> None:
    reset_stash.decisions = 3

    result = runner.invoke(app, ["db", "reset", "--yes"])

    assert reset_stash.calls == ["stash", "restore"]
    assert "Kept 3 match decision(s)" in result.output


def test_reset_rebuilds_the_schema_once_confirmed(
    runner: CliRunner, alembic: RecordingAlembic
) -> None:
    result = runner.invoke(app, ["db", "reset"], input="y\n")

    assert result.exit_code == 0
    assert alembic.calls == [("downgrade", "base"), ("upgrade", "head")]


def test_reset_can_skip_the_prompt(runner: CliRunner, alembic: RecordingAlembic) -> None:
    result = runner.invoke(app, ["db", "reset", "--yes"])

    assert result.exit_code == 0
    assert alembic.calls == [("downgrade", "base"), ("upgrade", "head")]


def test_alembic_config_points_at_the_project_ini() -> None:
    config = db_command.alembic_config()

    assert Path(str(config.config_file_name)).name == "alembic.ini"
    assert Path(str(config.get_main_option("script_location"))).name == "migrations"


def test_a_missing_ini_is_reported_clearly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(db_command, "find_project_root", lambda: Path("/nonexistent"))

    with pytest.raises(typer.BadParameter, match=r"alembic\.ini not found"):
        db_command.alembic_config()


@pytest.mark.usefixtures("alembic")
def test_reset_carries_the_login_across(runner: CliRunner, token_store: FakeTokenStore) -> None:
    """Resetting scraped data is not the same as unlinking the account."""
    token = UserToken(
        client_id="client",
        access_token="access",
        refresh_token="refresh",
        expires_at=datetime.now(UTC) + timedelta(hours=1),
        scopes=("user-library-read",),
        obtained_at=datetime.now(UTC),
    )
    token_store.tokens["client"] = token

    result = runner.invoke(app, ["db", "reset", "--yes"])

    assert result.exit_code == 0
    assert token_store.tokens["client"].refresh_token == "refresh"
    assert "Kept 1 stored login" in result.output


@pytest.mark.usefixtures("alembic")
def test_reset_says_nothing_about_logins_when_there_are_none(runner: CliRunner) -> None:
    result = runner.invoke(app, ["db", "reset", "--yes"])

    assert result.exit_code == 0
    assert "stored login" not in result.output
