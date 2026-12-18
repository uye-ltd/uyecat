import json
import logging
import os
from collections.abc import Callable, Generator
from pathlib import Path
from typing import Any

import pytest

from spotify_scraper.core.settings import (
    ApiSettings,
    BandcampSettings,
    DbSettings,
    DiscogsSettings,
    ScrapeSettings,
    Settings,
)

FIXTURES = Path(__file__).parent / "fixtures" / "spotify"


@pytest.fixture
def clean_root_logger() -> Generator[logging.Logger]:
    root = logging.getLogger()
    original_handlers, original_level = root.handlers[:], root.level
    root.handlers = []
    yield root
    for h in root.handlers:
        h.close()
    root.handlers = original_handlers
    root.setLevel(original_level)


def load_fixture(name: str) -> dict[str, Any]:
    """Read a recorded Spotify response from ``tests/fixtures/spotify``."""
    payload: dict[str, Any] = json.loads((FIXTURES / f"{name}.json").read_text())
    return payload


@pytest.fixture
def spotify_fixture() -> Callable[[str], dict[str, Any]]:
    return load_fixture


def make_api_settings(**overrides: Any) -> ApiSettings:  # noqa: ANN401
    """Build settings that ignore any developer ``.env`` so tests stay hermetic."""
    return ApiSettings(_env_file=None, **overrides)  # type: ignore[call-arg]


def make_discogs_settings(**overrides: Any) -> DiscogsSettings:  # noqa: ANN401
    """Discogs settings that ignore ``.env`` (and so any real token)."""
    return DiscogsSettings(_env_file=None, **overrides)  # type: ignore[call-arg]


def make_bandcamp_settings(**overrides: Any) -> BandcampSettings:  # noqa: ANN401
    """Bandcamp settings that ignore ``.env``."""
    return BandcampSettings(_env_file=None, **overrides)  # type: ignore[call-arg]


@pytest.fixture(autouse=True)
def _no_ambient_discogs_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep a developer's exported Discogs variables out of the tests."""
    for name in list(os.environ):
        if name.upper().startswith("SPOTIFY_SCRAPER_DISCOGS_"):
            monkeypatch.delenv(name)


def make_settings(
    discogs: DiscogsSettings | None = None,
    **api_overrides: Any,  # noqa: ANN401
) -> Settings:
    """Root settings built without reading any ``.env``."""
    return Settings(
        discogs=discogs or make_discogs_settings(),
        bandcamp=make_bandcamp_settings(),
        api=make_api_settings(**api_overrides),
        db=DbSettings(_env_file=None),  # type: ignore[call-arg]
        scrape=ScrapeSettings(_env_file=None),  # type: ignore[call-arg]
    )
