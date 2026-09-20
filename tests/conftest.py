import json
import logging
from collections.abc import Callable, Generator
from pathlib import Path
from typing import Any

import pytest

from spotify_scraper.core.settings import ApiSettings, DbSettings, ScrapeSettings, Settings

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


def make_settings(**api_overrides: Any) -> Settings:  # noqa: ANN401
    """Root settings built without reading any ``.env``."""
    return Settings(
        api=make_api_settings(**api_overrides),
        db=DbSettings(_env_file=None),  # type: ignore[call-arg]
        scrape=ScrapeSettings(_env_file=None),  # type: ignore[call-arg]
    )
