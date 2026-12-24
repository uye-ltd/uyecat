import json
from collections.abc import Iterable
from functools import cache
from typing import Annotated

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from sqlalchemy import URL

from uyecat.domain.models import AlbumGroup

DEFAULT_INCLUDE_GROUPS = ("album", "single", "compilation", "appears_on")
DEFAULT_ALBUM_GROUPS = (AlbumGroup.album, AlbumGroup.single)


class ApiSettings(BaseSettings):
    """Spotify Web API client settings (``UYECAT_*``)."""

    client_id: str = ""
    client_secret: SecretStr = SecretStr("")
    base_url: str = "https://api.spotify.com/v1"
    token_url: str = "https://accounts.spotify.com/api/token"  # noqa: S105
    timeout: float = 30.0
    concurrency: int = Field(default=5, ge=1, le=64)
    requests_per_second: float = Field(default=8.0, gt=0)
    max_retries: int = Field(default=5, ge=0)
    backoff_base: float = Field(default=0.5, gt=0)
    backoff_max: float = Field(default=60.0, gt=0)
    # Spotify answers an exhausted daily quota with a Retry-After of many hours. Waiting
    # that out is indistinguishable from a hang, so past this the run stops instead.
    max_retry_after: float = Field(default=300.0, gt=0)
    # Behaviour the OpenAPI schema does not describe, such as the `label:` search filter.
    # Off by default: unlike a deprecated endpoint, it carries no promise at all.
    allow_undocumented: bool = False
    # Loopback redirect for the PKCE login. Spotify rejects `localhost` and wildcards, so
    # this must stay an explicit 127.0.0.1 URL and match the Dashboard entry exactly.
    redirect_host: str = "127.0.0.1"
    redirect_port: int = Field(default=8888, ge=1, le=65535)
    login_timeout: float = Field(default=300.0, gt=0)
    # Batch endpoints (/artists, /albums, /tracks) are marked deprecated in the OpenAPI spec but
    # cut request volume by ~20x, and they still answer for this app. On by default; the gateway
    # disables them for the rest of a run on the first refusal and falls back to singular reads.
    allow_deprecated: bool = True

    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="UYECAT_",
        extra="ignore",
        case_sensitive=False,
    )

    @property
    def has_credentials(self) -> bool:
        return bool(self.client_id and self.client_secret.get_secret_value())

    @property
    def redirect_uri(self) -> str:
        return f"http://{self.redirect_host}:{self.redirect_port}/callback"


class DbSettings(BaseSettings):
    """Postgres connection settings (``UYECAT_DB_*``)."""

    host: str = "localhost"
    port: int = 5432
    user: str = "spotify"
    password: SecretStr = SecretStr("spotify")
    name: str = "spotify"
    url: str | None = None
    echo: bool = False
    pool_size: int = Field(default=5, ge=1)
    max_overflow: int = Field(default=10, ge=0)

    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="UYECAT_DB_",
        extra="ignore",
        case_sensitive=False,
    )

    def dsn(self, *, driver: str = "postgresql+asyncpg") -> str:
        """Build a SQLAlchemy URL, honouring an explicit ``url`` override."""
        if self.url:
            return self.url
        url = URL.create(
            driver,
            username=self.user,
            password=self.password.get_secret_value(),
            host=self.host,
            port=self.port,
            database=self.name,
        )
        return url.render_as_string(hide_password=False)


ANONYMOUS_DISCOGS_RATE = 25
TOKEN_DISCOGS_RATE = 60


class DiscogsSettings(BaseSettings):
    """Discogs API client settings (``UYECAT_DISCOGS_*``)."""

    token: SecretStr = SecretStr("")
    base_url: str = "https://api.discogs.com"
    # Discogs allows 25 requests a minute without a token and 60 with one; unset picks that.
    requests_per_minute: int | None = Field(default=None, ge=1)
    timeout: float = 30.0
    max_retries: int = Field(default=5, ge=0)
    backoff_base: float = Field(default=1.0, gt=0)
    backoff_max: float = Field(default=60.0, gt=0)
    # A Retry-After longer than this stops the run instead of sleeping through it.
    max_retry_after: float = Field(default=300.0, gt=0)
    # Empty means httpx's own User-Agent: Discogs has refused agents that name a tool.
    user_agent: str = ""
    store_raw_payloads: bool = True

    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="UYECAT_DISCOGS_",
        extra="ignore",
        case_sensitive=False,
    )

    @field_validator("requests_per_minute", mode="before")
    @classmethod
    def _blank_rate_is_default(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @property
    def has_token(self) -> bool:
        return bool(self.token.get_secret_value().strip())

    @property
    def rate_per_minute(self) -> int:
        if self.requests_per_minute is not None:
            return self.requests_per_minute
        return TOKEN_DISCOGS_RATE if self.has_token else ANONYMOUS_DISCOGS_RATE


class BandcampSettings(BaseSettings):
    """Settings for collecting Bandcamp (``UYECAT_BANDCAMP_*``).

    The fetcher honours ``requests_per_second``, ``timeout`` and ``max_retry_after``;
    ``store_raw_payloads`` controls the use case's raw-document storage. ``user_agent`` and
    ``cookies`` let a run present itself like a browser. Accounts on their own domain need that
    of the User-Agent to get past the redirect between the domain and ``*.bandcamp.com``;
    cookies are never sent to such a domain.
    """

    # Politeness ceiling: one request per two seconds.
    requests_per_second: float = Field(default=0.5, gt=0)
    timeout: float = Field(default=30.0, gt=0)
    # A wait asked for by the source that is longer than this stops the run instead.
    max_retry_after: float = Field(default=300.0, gt=0)
    store_raw_payloads: bool = True
    # Empty uses a browser-like User-Agent: Bandcamp loops a plain client on an account's own
    # domain; setting this overrides it (and an explicit blank is the same default).
    user_agent: str = ""
    # Cookies for bandcamp.com and its subdomains only: a ``name=value; ...`` header string or
    # a mapping.
    cookies: Annotated[str | dict[str, str], NoDecode] = ""
    # Optional TRAWL instance used only as a fallback when Bandcamp refuses or challenges a
    # direct request; empty keeps direct HTTP only.
    trawl_url: str = ""
    # How long one TRAWL scrape may take (also sent as TRAWL's ``maxTimeout``).
    trawl_timeout: float = Field(default=90.0, gt=0)

    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="UYECAT_BANDCAMP_",
        extra="ignore",
        case_sensitive=False,
        hide_input_in_errors=True,  # cookies hold a session
    )

    @field_validator("cookies", mode="before")
    @classmethod
    def _cookies_mapping(cls, value: object) -> object:
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return ""
            if text.startswith("{"):
                try:
                    decoded = json.loads(text)
                except json.JSONDecodeError:
                    # Read as a header string this would make a cookie with a garbage name.
                    raise ValueError("cookies start with '{' but are not valid JSON") from None
                if isinstance(decoded, dict):
                    return {str(key): str(item) for key, item in decoded.items()}
        return value


class ScrapeSettings(BaseSettings):
    """Scrape behaviour settings (``UYECAT_*``)."""

    market: str | None = "US"
    # NoDecode: the variable is a comma-separated list, not the JSON pydantic-settings expects.
    include_groups: Annotated[tuple[str, ...], NoDecode] = DEFAULT_INCLUDE_GROUPS
    fetch_tracks: bool = True
    fetch_full_tracks: bool = True
    store_raw_payloads: bool = True
    album_page_size: int = Field(default=50, ge=1, le=50)
    track_page_size: int = Field(default=50, ge=1, le=50)
    search_limit: int = Field(default=10, ge=1, le=50)

    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="UYECAT_",
        extra="ignore",
        case_sensitive=False,
    )

    @property
    def album_groups(self) -> tuple[AlbumGroup, ...]:
        """``include_groups`` as domain values, falling back to the two always present."""
        groups = tuple(AlbumGroup(group) for group in self.include_groups)
        return groups or DEFAULT_ALBUM_GROUPS

    @field_validator("market", mode="before")
    @classmethod
    def _blank_market_is_none(cls, value: str | None) -> str | None:
        """Treat an empty ``UYECAT_MARKET`` as "no market filter"."""
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("include_groups", mode="before")
    @classmethod
    def _split_include_groups(cls, value: str | tuple[str, ...]) -> tuple[str, ...]:
        """Accept a comma-separated string as well as a sequence, of known groups only."""
        parts = value.split(",") if isinstance(value, str) else value
        return _album_groups(parts)


def parse_album_groups(raw: str) -> tuple[AlbumGroup, ...]:
    """Read a comma-separated list of release groups, falling back to the two core ones."""
    return _album_groups(raw.split(",")) or DEFAULT_ALBUM_GROUPS


def _album_groups(names: Iterable[str]) -> tuple[AlbumGroup, ...]:
    groups = tuple(name.strip() for name in names if name.strip())
    for name in groups:
        if name not in AlbumGroup:
            raise ValueError(f"{name!r} is not a release group; use {', '.join(AlbumGroup)}")
    return tuple(AlbumGroup(name) for name in groups)


class Settings(BaseSettings):
    """Root application settings composed of the per-domain sections."""

    api: ApiSettings = Field(default_factory=ApiSettings)
    db: DbSettings = Field(default_factory=DbSettings)
    scrape: ScrapeSettings = Field(default_factory=ScrapeSettings)
    discogs: DiscogsSettings = Field(default_factory=DiscogsSettings)
    bandcamp: BandcampSettings = Field(default_factory=BandcampSettings)

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


@cache
def get_settings() -> Settings:
    return Settings()


def settings_for_market(market: str | None) -> Settings:
    """Return the settings with another market; a blank one means "no market filter"."""
    settings = get_settings()
    # `model_copy` does not run the validator that gives a blank `UYECAT_MARKET` that meaning.
    market = market if market and market.strip() else None
    return settings.model_copy(
        update={"scrape": settings.scrape.model_copy(update={"market": market})}
    )
