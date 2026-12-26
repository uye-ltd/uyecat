import logging
from collections.abc import Generator
from typing import Any

import pytest

from uyecat.settings import DiscogsSettings
from uyecat_tests.helpers import (
    drop_discogs_env,
    make_api_settings,
    make_bandcamp_settings,
    make_discogs_settings,
)
from uyecat_tests.public_hosts import offline_names
from uyemanager.core.settings import (
    DbSettings,
    KeycloakSettings,
    NotifySettings,
    ScrapeSettings,
    ServerSettings,
    Settings,
    WorkerSettings,
)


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


@pytest.fixture(autouse=True)
def _no_ambient_discogs_env(monkeypatch: pytest.MonkeyPatch) -> None:
    drop_discogs_env(monkeypatch)


@pytest.fixture(autouse=True)
def _no_name_lookups(monkeypatch: pytest.MonkeyPatch) -> None:
    offline_names(monkeypatch)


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
        worker=WorkerSettings(_env_file=None),  # type: ignore[call-arg]
        server=ServerSettings(_env_file=None),  # type: ignore[call-arg]
        keycloak=KeycloakSettings(_env_file=None),  # type: ignore[call-arg]
        notify=NotifySettings(_env_file=None),  # type: ignore[call-arg]
    )
