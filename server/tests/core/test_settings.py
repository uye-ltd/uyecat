import pytest
from pydantic import SecretStr, ValidationError
from sqlalchemy import make_url

from uyecat.domain.models import (
    AlbumGroup,
)
from uyecat.settings import (
    ApiSettings,
)
from uyecat_tests.helpers import (
    make_api_settings,
)
from uyemanager.core.settings import (
    DEFAULT_ALBUM_GROUPS,
    DEFAULT_INCLUDE_GROUPS,
    DbSettings,
    ScrapeSettings,
    get_settings,
    parse_album_groups,
    settings_for_market,
)


def db_settings(**overrides: object) -> DbSettings:
    return DbSettings(_env_file=None, **overrides)  # type: ignore[call-arg, arg-type]


def scrape_settings(**overrides: object) -> ScrapeSettings:
    return ScrapeSettings(_env_file=None, **overrides)  # type: ignore[call-arg, arg-type]


# --- api -------------------------------------------------------------------


def test_credentials_are_reported_as_missing_when_blank() -> None:
    assert make_api_settings(client_id="", client_secret=SecretStr("")).has_credentials is False
    assert make_api_settings(client_id="id", client_secret=SecretStr("")).has_credentials is False
    assert make_api_settings(client_id="id", client_secret=SecretStr("s")).has_credentials is True


def test_api_settings_read_the_prefixed_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("UYECAT_CLIENT_ID", "from-env")
    monkeypatch.setenv("UYECAT_CONCURRENCY", "12")

    settings = ApiSettings(_env_file=None)  # type: ignore[call-arg]

    assert settings.client_id == "from-env"
    assert settings.concurrency == 12


@pytest.mark.parametrize(("field", "value"), [("concurrency", 0), ("requests_per_second", 0)])
def test_out_of_range_values_are_rejected(field: str, value: int) -> None:
    with pytest.raises(ValidationError):
        make_api_settings(**{field: value})


def test_batch_endpoints_are_enabled_by_default() -> None:
    """Deprecated batch endpoints cut requests over 10x and still answer; opt out explicitly."""
    assert make_api_settings().allow_deprecated is True


def test_batch_endpoints_can_be_turned_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("UYECAT_ALLOW_DEPRECATED", "false")

    assert ApiSettings(_env_file=None).allow_deprecated is False  # type: ignore[call-arg]


def test_the_secret_is_not_exposed_by_repr() -> None:
    settings = make_api_settings(client_id="id", client_secret=SecretStr("top-secret"))

    assert "top-secret" not in repr(settings)


# --- database --------------------------------------------------------------


def test_dsn_is_assembled_from_the_parts() -> None:
    dsn = db_settings(host="db", port=6543, user="u", password=SecretStr("p"), name="n").dsn()

    assert dsn == "postgresql+asyncpg://u:p@db:6543/n"


def test_reserved_characters_in_the_password_survive_the_dsn() -> None:
    url = make_url(db_settings(host="db", password=SecretStr("p@ss/w%rd:#")).dsn())

    assert (url.host, url.password) == ("db", "p@ss/w%rd:#")


def test_an_explicit_url_wins() -> None:
    override = "postgresql+asyncpg://other/db"

    assert db_settings(url=override).dsn() == override


def test_a_blank_url_falls_back_to_the_parts() -> None:
    assert db_settings(url="").dsn().startswith("postgresql+asyncpg://")


def test_the_driver_can_be_swapped() -> None:
    dsn = db_settings(user="u", password=SecretStr("p")).dsn(driver="postgresql+psycopg")

    assert dsn.startswith("postgresql+psycopg://")


def test_a_blank_database_url_counts_as_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    """Compose sets it blank so that a URL in ``.env`` cannot reach the containers."""
    monkeypatch.setenv("UYECAT_DB_URL", "")

    assert make_url(db_settings(host="postgres").dsn()).host == "postgres"


# --- scrape ----------------------------------------------------------------


def test_include_groups_accept_a_comma_separated_string() -> None:
    assert scrape_settings(include_groups="album, single").include_groups == ("album", "single")


def test_include_groups_are_comma_separated_in_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("UYECAT_INCLUDE_GROUPS", "album,single")

    assert scrape_settings().include_groups == ("album", "single")


def test_include_groups_default_to_every_release_kind() -> None:
    assert scrape_settings().include_groups == DEFAULT_INCLUDE_GROUPS


@pytest.mark.parametrize("value", ["", "   "])
def test_a_blank_market_means_no_market_filter(value: str) -> None:
    assert scrape_settings(market=value).market is None


@pytest.mark.parametrize(("value", "market"), [("", None), (" ", None), (None, None), ("DE", "DE")])
def test_the_market_of_one_run_follows_the_same_rule(value: str | None, market: str | None) -> None:
    assert settings_for_market(value).scrape.market == market


def test_a_market_is_kept_verbatim() -> None:
    assert scrape_settings(market="DE").market == "DE"


def test_page_sizes_are_capped_at_the_api_maximum() -> None:
    with pytest.raises(ValidationError):
        scrape_settings(track_page_size=51)


def test_get_settings_is_cached() -> None:
    assert get_settings() is get_settings()


# --- release groups ---------------------------------------------------------


def test_release_groups_are_read_from_a_list() -> None:
    assert parse_album_groups("album,single") == (AlbumGroup.album, AlbumGroup.single)


def test_spacing_around_release_groups_is_ignored() -> None:
    assert parse_album_groups(" album , appears_on ") == (AlbumGroup.album, AlbumGroup.appears_on)


def test_an_empty_list_of_release_groups_falls_back() -> None:
    assert parse_album_groups("") == DEFAULT_ALBUM_GROUPS
    assert parse_album_groups(" , ") == DEFAULT_ALBUM_GROUPS


def test_an_unknown_release_group_is_rejected() -> None:
    with pytest.raises(ValueError, match=r"'sideways'.*album, single, compilation, appears_on"):
        parse_album_groups("album,sideways")


def test_an_unknown_configured_release_group_fails_with_the_settings() -> None:
    with pytest.raises(ValidationError, match=r"'sideways'.*album, single, compilation"):
        scrape_settings(include_groups="album,sideways")
