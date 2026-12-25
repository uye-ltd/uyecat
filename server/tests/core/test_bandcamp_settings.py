import pytest
from pydantic import ValidationError

from tests.conftest import (
    make_settings,
)
from uyecat.settings import (
    BandcampSettings,
)
from uyecat_tests.helpers import (
    make_bandcamp_settings,
)


def test_defaults() -> None:
    settings = make_bandcamp_settings()

    assert settings.requests_per_second == 0.5
    assert settings.timeout == 30.0
    assert settings.max_retry_after == 300.0
    assert settings.store_raw_payloads
    assert settings.user_agent == ""
    assert settings.cookies == ""
    assert settings.trawl_url == ""
    assert settings.trawl_timeout == 90.0


def test_variables_use_the_bandcamp_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("UYECAT_BANDCAMP_REQUESTS_PER_SECOND", "0.2")
    monkeypatch.setenv("UYECAT_BANDCAMP_STORE_RAW_PAYLOADS", "false")
    monkeypatch.setenv("UYECAT_BANDCAMP_USER_AGENT", "agent/1")
    monkeypatch.setenv("UYECAT_BANDCAMP_COOKIES", "cart=abc; theme=dark")
    monkeypatch.setenv("UYECAT_BANDCAMP_TRAWL_URL", "http://trawl.example.com:8191")
    monkeypatch.setenv("UYECAT_BANDCAMP_TRAWL_TIMEOUT", "45")

    settings = BandcampSettings(_env_file=None)  # type: ignore[call-arg]

    assert settings.requests_per_second == 0.2
    assert not settings.store_raw_payloads
    assert settings.user_agent == "agent/1"
    assert settings.cookies == "cart=abc; theme=dark"
    assert settings.trawl_url == "http://trawl.example.com:8191"
    assert settings.trawl_timeout == 45.0


def test_cookies_may_be_given_as_a_json_object(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("UYECAT_BANDCAMP_COOKIES", '{"cart": "abc"}')

    settings = BandcampSettings(_env_file=None)  # type: ignore[call-arg]

    assert settings.cookies == {"cart": "abc"}


@pytest.mark.parametrize("cookies", ['{"identity": "s3cret"', "{identity=s3cret}"])
def test_broken_json_cookies_are_refused_without_being_shown(
    monkeypatch: pytest.MonkeyPatch, cookies: str
) -> None:
    monkeypatch.setenv("UYECAT_BANDCAMP_COOKIES", cookies)

    with pytest.raises(ValidationError, match="not valid JSON") as excinfo:
        BandcampSettings(_env_file=None)  # type: ignore[call-arg]

    assert "s3cret" not in str(excinfo.value)


def test_a_non_positive_rate_is_refused() -> None:
    with pytest.raises(ValidationError):
        make_bandcamp_settings(requests_per_second=0)


def test_settings_compose_the_bandcamp_section() -> None:
    assert make_settings().bandcamp.requests_per_second == 0.5
