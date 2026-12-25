import logging

import pytest
from typer.testing import CliRunner

from uyemanager.cli.app import (
    app,
)
from uyemanager.utils.log import (
    show_http_logs,
)


def test_version_output_contains_app_name(runner: CliRunner) -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert "uyecat" in result.output


@pytest.mark.parametrize("flag", ["--authors", "-A"])
def test_authors_flag_shows_author_name(runner: CliRunner, flag: str) -> None:
    result = runner.invoke(app, [flag])
    assert result.exit_code == 0
    assert "Igor Lashkov" in result.output


def test_help_lists_every_command_group(runner: CliRunner) -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for group in ("scrape", "search", "show", "db", "completion"):
        assert group in result.output


def test_verbose_shows_the_http_requests(
    runner: CliRunner, clean_root_logger: logging.Logger
) -> None:
    """They are silenced by default, so the flag has to bring them back."""
    _ = clean_root_logger
    show_http_logs(shown=False)

    assert runner.invoke(app, ["--verbose", "completion", "--help"]).exit_code == 0

    assert logging.getLogger("httpx").isEnabledFor(logging.INFO)


def test_unknown_command_fails(runner: CliRunner) -> None:
    assert runner.invoke(app, ["nonsense"]).exit_code != 0


def test_invalid_output_format_fails(runner: CliRunner) -> None:
    result = runner.invoke(app, ["--output-format", "xml", "show", "stats"])
    assert result.exit_code != 0
