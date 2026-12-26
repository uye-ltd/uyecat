from collections.abc import Callable
from typing import Any

import pytest

from uyecat_tests.helpers import drop_discogs_env, load_fixture
from uyecat_tests.public_hosts import offline_names


@pytest.fixture
def spotify_fixture() -> Callable[[str], dict[str, Any]]:
    return load_fixture


@pytest.fixture(autouse=True)
def _no_ambient_discogs_env(monkeypatch: pytest.MonkeyPatch) -> None:
    drop_discogs_env(monkeypatch)


@pytest.fixture(autouse=True)
def _no_name_lookups(monkeypatch: pytest.MonkeyPatch) -> None:
    offline_names(monkeypatch)
