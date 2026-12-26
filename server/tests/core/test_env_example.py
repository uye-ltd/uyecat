"""`cp .env.example .env` is the documented first step, so that file must load as it is."""

import os
from pathlib import Path
from typing import Any

import pytest
from pydantic_settings import BaseSettings

from uyecat.settings import (
    ApiSettings,
    BandcampSettings,
    DiscogsSettings,
)
from uyemanager.core.settings import (
    DbSettings,
    KeycloakSettings,
    NotifySettings,
    ScrapeSettings,
    ServerSettings,
    WorkerSettings,
)
from uyemanager.utils.console import (
    ConsoleConfig,
)
from uyemanager.utils.log import (
    LogConfig,
)

ENV_EXAMPLE = Path(__file__).parents[2] / ".env.example"


@pytest.fixture(autouse=True)
def _no_ambient_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in list(os.environ):
        if name.upper().startswith("UYECAT_"):
            monkeypatch.delenv(name)


def load(settings: type[BaseSettings], env_file: Path | None) -> dict[str, Any]:
    return settings(_env_file=env_file).model_dump()


@pytest.mark.parametrize(
    "settings",
    [
        ApiSettings,
        BandcampSettings,
        DiscogsSettings,
        KeycloakSettings,
        LogConfig,
        NotifySettings,
        ScrapeSettings,
        ServerSettings,
        WorkerSettings,
    ],
)
def test_the_example_states_the_defaults(settings: type[BaseSettings]) -> None:
    assert load(settings, ENV_EXAMPLE) == load(settings, None)


# ConsoleConfig mirrors all of Rich's `Console`; the example lists only the few worth setting.
@pytest.mark.parametrize(
    "settings",
    [
        ApiSettings,
        BandcampSettings,
        DbSettings,
        DiscogsSettings,
        KeycloakSettings,
        LogConfig,
        NotifySettings,
        ScrapeSettings,
        ServerSettings,
        WorkerSettings,
    ],
)
def test_the_example_lists_every_variable(settings: type[BaseSettings]) -> None:
    prefix = settings.model_config["env_prefix"]
    listed = {line.partition("=")[0] for line in ENV_EXAMPLE.read_text().splitlines()}

    assert {f"{prefix}{field}".upper() for field in settings.model_fields} <= listed


def test_the_example_database_settings_give_the_default_address() -> None:
    example = DbSettings(_env_file=ENV_EXAMPLE)  # type: ignore[call-arg]

    assert example.dsn() == DbSettings(_env_file=None).dsn()  # type: ignore[call-arg]


def test_the_example_console_settings_load() -> None:
    assert ConsoleConfig(_env_file=ENV_EXAMPLE).width is None  # type: ignore[call-arg]


@pytest.mark.parametrize(
    "address",
    [
        "https://cat.uye.rocks/spotify/callback",
        "http://127.0.0.1:8041/spotify/callback",
    ],
)
def test_the_spotify_return_address_is_taken_as_it_is(address: str) -> None:
    settings = ServerSettings(_env_file=None, spotify_redirect_uri=address)  # type: ignore[call-arg]

    assert settings.spotify_redirect_uri == address


@pytest.mark.parametrize(
    "address",
    [
        "http://localhost:8041/spotify/callback",
        "https://localhost/spotify/callback",
        "http://cat.uye.rocks/spotify/callback",
        "https://cat.uye.rocks/elsewhere",
        "https://cat.uye.rocks/spotify/callback?next=1",
    ],
)
def test_a_return_address_spotify_would_not_take_is_refused(address: str) -> None:
    with pytest.raises(ValueError, match="spotify/callback"):
        ServerSettings(_env_file=None, spotify_redirect_uri=address)  # type: ignore[call-arg]


@pytest.mark.parametrize(
    "variables",
    [
        {"URL": "http://tg-alerter:8000"},
        {"SECRET": "made-up-secret-0123456789"},
        {"URL": "http://tg-alerter:8000", "SECRET": "tiny-pass"},
        {"WEB_URL": "http://web.test"},
    ],
)
def test_notifications_take_an_address_with_its_secret(
    monkeypatch: pytest.MonkeyPatch, variables: dict[str, str]
) -> None:
    for name, value in variables.items():
        monkeypatch.setenv(f"UYECAT_NOTIFY_{name}", value)

    with pytest.raises(ValueError, match="NotifySettings") as caught:
        NotifySettings(_env_file=None)  # type: ignore[call-arg]

    assert variables.get("SECRET", "made-up") not in str(caught.value)
