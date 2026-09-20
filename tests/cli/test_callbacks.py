"""Unit tests for CLI callbacks not exercised via integration tests."""

from unittest.mock import MagicMock, patch

import pytest
from typer import Exit

from spotify_scraper.cli.callbacks.meta import summary_cb


def test_summary_cb_noop_when_false() -> None:
    summary_cb(False)  # must not raise


def test_summary_cb_prints_summary_and_exits() -> None:
    mock_meta = MagicMock()
    mock_meta.__getitem__ = MagicMock(return_value="A template CLI app.")
    mock_console = MagicMock()

    with (
        patch("spotify_scraper.cli.callbacks.meta.get_project_meta", return_value=mock_meta),
        patch("spotify_scraper.cli.callbacks.meta.get_console", return_value=mock_console),
        pytest.raises(Exit),
    ):
        summary_cb(True)

    mock_console.print.assert_called_once()
