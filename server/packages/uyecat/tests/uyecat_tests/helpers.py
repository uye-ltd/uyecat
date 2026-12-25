"""Settings and recorded payloads, built without a developer's environment."""

import json
import os
from pathlib import Path
from typing import Any

import pytest

from uyecat.settings import ApiSettings, BandcampSettings, DiscogsSettings

FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> dict[str, Any]:
    """Read a recorded Spotify response from ``fixtures/spotify``."""
    payload: dict[str, Any] = json.loads((FIXTURES / "spotify" / f"{name}.json").read_text())
    return payload


def make_api_settings(**overrides: Any) -> ApiSettings:  # noqa: ANN401
    """Build settings that ignore any developer ``.env`` so tests stay hermetic."""
    return ApiSettings(_env_file=None, **overrides)  # type: ignore[call-arg]


def make_discogs_settings(**overrides: Any) -> DiscogsSettings:  # noqa: ANN401
    """Discogs settings that ignore ``.env`` (and so any real token)."""
    return DiscogsSettings(_env_file=None, **overrides)  # type: ignore[call-arg]


def make_bandcamp_settings(**overrides: Any) -> BandcampSettings:  # noqa: ANN401
    """Bandcamp settings that ignore ``.env``."""
    return BandcampSettings(_env_file=None, **overrides)  # type: ignore[call-arg]


def drop_discogs_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep a developer's exported Discogs variables out of the tests."""
    for name in list(os.environ):
        if name.upper().startswith("UYECAT_DISCOGS_"):
            monkeypatch.delenv(name)
