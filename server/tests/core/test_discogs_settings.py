import pytest
from pydantic import SecretStr

from tests.conftest import (
    make_settings,
)
from uyecat.settings import (
    DiscogsSettings,
)
from uyecat_tests.helpers import (
    make_discogs_settings,
)


def test_defaults() -> None:
    settings = make_discogs_settings()

    assert not settings.has_token
    assert settings.base_url == "https://api.discogs.com"
    assert settings.user_agent == ""
    assert settings.requests_per_minute == 60
    assert settings.store_raw_payloads


def test_variables_use_the_discogs_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("UYECAT_DISCOGS_TOKEN", "abc")
    monkeypatch.setenv("UYECAT_DISCOGS_REQUESTS_PER_MINUTE", "")
    monkeypatch.setenv("UYECAT_DISCOGS_STORE_RAW_PAYLOADS", "false")

    settings = DiscogsSettings(_env_file=None)  # type: ignore[call-arg]

    assert settings.token.get_secret_value() == "abc"
    assert settings.has_token
    assert settings.requests_per_minute == 60  # blank means the default, as in older .env files
    assert not settings.store_raw_payloads
    assert "abc" not in repr(settings)


def test_tests_do_not_see_a_developers_exported_token() -> None:
    # conftest strips UYECAT_DISCOGS_* from the environment for every test.
    assert not make_discogs_settings().has_token


def test_settings_compose_the_discogs_section() -> None:
    settings = make_settings(discogs=make_discogs_settings(token=SecretStr("x")))

    assert settings.discogs.has_token
