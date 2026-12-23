import pytest
from pydantic import ValidationError

from tests.conftest import make_bandcamp_settings, make_settings
from uyecat.core.settings import BandcampSettings


def test_defaults() -> None:
    settings = make_bandcamp_settings()

    assert settings.requests_per_second == 0.5
    assert settings.timeout == 30.0
    assert settings.max_retry_after == 300.0
    assert settings.store_raw_payloads
    assert settings.user_agent == ""
    assert settings.cookies == ""


def test_variables_use_the_bandcamp_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("UYECAT_BANDCAMP_REQUESTS_PER_SECOND", "0.2")
    monkeypatch.setenv("UYECAT_BANDCAMP_STORE_RAW_PAYLOADS", "false")
    monkeypatch.setenv("UYECAT_BANDCAMP_USER_AGENT", "agent/1")
    monkeypatch.setenv("UYECAT_BANDCAMP_COOKIES", "cart=abc; theme=dark")

    settings = BandcampSettings(_env_file=None)  # type: ignore[call-arg]

    assert settings.requests_per_second == 0.2
    assert not settings.store_raw_payloads
    assert settings.user_agent == "agent/1"
    assert settings.cookies == "cart=abc; theme=dark"


def test_cookies_may_be_given_as_a_json_object(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("UYECAT_BANDCAMP_COOKIES", '{"cart": "abc"}')

    settings = BandcampSettings(_env_file=None)  # type: ignore[call-arg]

    assert settings.cookies == {"cart": "abc"}


def test_a_non_positive_rate_is_refused() -> None:
    with pytest.raises(ValidationError):
        make_bandcamp_settings(requests_per_second=0)


def test_settings_compose_the_bandcamp_section() -> None:
    assert make_settings().bandcamp.requests_per_second == 0.5
