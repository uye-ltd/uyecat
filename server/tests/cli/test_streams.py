"""With `--output-format json` stdout carries the document and nothing else."""

import asyncio
import json
import os
import signal
import webbrowser

import pytest
from alembic.util import CommandError
from typer.testing import CliRunner

from uyecat_tests.factories import (
    ARTIST_ID,
)
from uyemanager.cli import (
    runner as runner_module,
)
from uyemanager.cli.app import (
    app,
)
from uyemanager.cli.commands import (
    auth as auth_command,
)
from uyemanager.cli.commands import (
    db as db_command,
)
from uyemanager.cli.progress import (
    RichProgressReporter,
    progress_for,
)
from uyemanager.core.container import (
    AppContext,
)
from uyemanager.core.settings import (
    Settings,
)
from uyemanager.utils.console import (
    get_error_console,
)
from uyemanager.utils.output import (
    OutputFormat,
)

pytestmark = pytest.mark.usefixtures("context")


def test_an_error_leaves_stdout_empty(runner: CliRunner) -> None:
    result = runner.invoke(app, ["--output-format", "json", "show", "artist", ARTIST_ID])

    assert result.exit_code == 1
    assert result.stdout == ""
    assert ARTIST_ID in result.stderr


def test_a_stop_request_is_announced_on_stderr(
    settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    async def handler(context: AppContext) -> None:
        os.kill(os.getpid(), signal.SIGINT)
        for _ in range(100):
            if context.stop.check() is not None:
                break
            await asyncio.sleep(0.01)

    runner_module.run_with_context(handler, settings=settings)

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "finishing the current item" in captured.err


def test_the_login_prompt_stays_out_of_the_document(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def no_code(*_: object, **__: object) -> str:
        return "code"

    monkeypatch.setattr(auth_command, "wait_for_code", no_code)
    monkeypatch.setattr(webbrowser, "open", lambda _: False)

    result = runner.invoke(
        app,
        ["--output-format", "json", "auth", "login", "--no-browser", "--scope", "x"],
    )

    assert json.loads(result.stdout)["logged_in"] is True
    assert "authorize" in result.stderr


def test_a_database_error_goes_to_stderr(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Failing:
        def current(self, *_: object, **__: object) -> None:
            raise CommandError("no such revision")

    monkeypatch.setattr(db_command, "command", Failing())

    result = runner.invoke(app, ["--output-format", "json", "db", "current"])

    assert result.exit_code == 1
    assert result.stdout == ""
    assert "no such revision" in result.stderr


def test_the_progress_bar_shares_the_console_of_the_warnings() -> None:
    """Drawn elsewhere, a live bar would overwrite the message about stopping."""
    with progress_for(OutputFormat.text, "Items") as reporter:
        assert isinstance(reporter, RichProgressReporter)
        assert reporter.console is get_error_console()
