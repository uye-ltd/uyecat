"""The sign of life a health check reads."""

import os
import time
from pathlib import Path

import pytest
from typer.testing import CliRunner

from uyemanager.cli.app import (
    app,
)
from uyemanager.core.settings import (
    get_settings,
)
from uyemanager.worker.alive import (
    is_alive,
    show_life,
)


def test_a_worker_is_alive_while_its_signs_are_fresh(tmp_path: Path) -> None:
    path = tmp_path / "alive"
    assert not is_alive(path)
    show_life(path)
    assert is_alive(path)
    long_ago = time.time() - 300
    os.utime(path, (long_ago, long_ago))
    assert not is_alive(path)


def test_the_check_answers_by_its_exit_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "alive"
    monkeypatch.setenv("UYECAT_WORKER_ALIVE_FILE", str(path))
    get_settings.cache_clear()
    try:
        assert CliRunner().invoke(app, ["worker", "--check"]).exit_code == 1
        show_life(path)
        assert CliRunner().invoke(app, ["worker", "--check"]).exit_code == 0
    finally:
        get_settings.cache_clear()
