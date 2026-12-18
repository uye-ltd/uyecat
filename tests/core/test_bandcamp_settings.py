import pytest
from pydantic import ValidationError

from spotify_scraper.core.settings import BandcampSettings
from tests.conftest import make_bandcamp_settings, make_settings


def test_defaults() -> None:
    settings = make_bandcamp_settings()

    assert settings.requests_per_second == 0.5
    assert settings.timeout == 30.0
    assert settings.max_retry_after == 300.0
    assert settings.store_raw_payloads


def test_variables_use_the_bandcamp_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SPOTIFY_SCRAPER_BANDCAMP_REQUESTS_PER_SECOND", "0.2")
    monkeypatch.setenv("SPOTIFY_SCRAPER_BANDCAMP_STORE_RAW_PAYLOADS", "false")

    settings = BandcampSettings(_env_file=None)  # type: ignore[call-arg]

    assert settings.requests_per_second == 0.2
    assert not settings.store_raw_payloads


def test_a_non_positive_rate_is_refused() -> None:
    with pytest.raises(ValidationError):
        make_bandcamp_settings(requests_per_second=0)


def test_settings_compose_the_bandcamp_section() -> None:
    assert make_settings().bandcamp.requests_per_second == 0.5
