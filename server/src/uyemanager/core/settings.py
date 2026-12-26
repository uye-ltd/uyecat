from collections.abc import Iterable
from functools import cache
from pathlib import Path
from tempfile import gettempdir
from typing import Annotated, Final, Literal, Self
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from sqlalchemy import URL

from uyecat.domain.models import (
    AlbumGroup,
)
from uyecat.settings import (
    ApiSettings,
    BandcampSettings,
    DiscogsSettings,
)

DEFAULT_INCLUDE_GROUPS = ("album", "single", "compilation", "appears_on")
DEFAULT_ALBUM_GROUPS = (AlbumGroup.album, AlbumGroup.single)
_REALM_URL: Final = r"^https?://[^\s?#]+[^\s?#/]$"
# The page of the web client that Spotify sends the browser back to.
SPOTIFY_CALLBACK_PATH: Final = "/spotify/callback"
_USERNAME: Final = r"^[A-Za-z0-9][A-Za-z0-9_-]{1,31}$"


class DbSettings(BaseSettings):
    """Postgres connection settings (``UYECAT_DB_*``)."""

    host: str = "localhost"
    port: int = 5432
    user: str = "spotify"
    password: SecretStr = SecretStr("spotify")
    name: str = "spotify"
    url: str | None = None
    # Of the owner role. When set, the API server brings the schema up to date as it starts.
    migration_url: SecretStr | None = None
    echo: bool = False
    pool_size: int = Field(default=5, ge=1)
    max_overflow: int = Field(default=10, ge=0)
    # The address is a PgBouncer that shares server connections between transactions.
    pgbouncer: bool = False

    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="UYECAT_DB_",
        extra="ignore",
        case_sensitive=False,
    )

    @field_validator("migration_url", mode="before")
    @classmethod
    def _blank_migration_url_is_none(cls, value: object) -> object:
        return None if value == "" else value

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


class WorkerSettings(BaseSettings):
    """Settings of ``uyecat worker`` (``UYECAT_WORKER_*``).

    What the user changes while it runs is in ``ScanSettings``.
    """

    # How often a source with nothing to do looks into the queue, in seconds.
    poll_interval: float = Field(default=5.0, gt=0)
    # Less than the ten seconds Docker waits before it kills.
    stop_timeout: float = Field(default=8.0, ge=0)
    alive_file: Path = Path(gettempdir(), "uyecat-worker.alive")

    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="UYECAT_WORKER_",
        # `UYECAT_WORKER_ALIVE_FILE=""` in `.env.example` means the default.
        env_ignore_empty=True,
        extra="ignore",
        case_sensitive=False,
    )


class ServerSettings(BaseSettings):
    """Settings of ``uyecat serve``, the HTTP API (``UYECAT_API_*``)."""

    # Production unless said otherwise, so that nothing made for development is on by accident.
    environment: Literal["development", "production", "test"] = "production"
    host: str = "127.0.0.1"
    port: int = Field(default=8040, ge=1, le=65535)
    # NoDecode: a comma-separated list. localhost and 127.0.0.1 are always accepted, for probes.
    allowed_hosts: Annotated[tuple[str, ...], NoDecode] = ("localhost", "127.0.0.1")
    # The demo user of the local `/auth/` routes, who needs no password.
    dev_user: str | None = Field(default=None, pattern=_USERNAME)
    # Where Spotify sends the browser back after a login from the web client: a page of the
    # client. It must be entered in the Spotify dashboard exactly as here. Without it the web
    # client offers no login. Never taken from the headers of a request.
    spotify_redirect_uri: str | None = None

    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="UYECAT_API_",
        env_ignore_empty=True,
        extra="ignore",
        case_sensitive=False,
        hide_input_in_errors=True,
    )

    @field_validator("allowed_hosts", mode="before")
    @classmethod
    def _split_hosts(cls, value: str | tuple[str, ...]) -> tuple[str, ...]:
        parts = value.split(",") if isinstance(value, str) else value
        return tuple(host.strip() for host in parts if host.strip())

    @field_validator("spotify_redirect_uri")
    @classmethod
    def _an_address_spotify_takes(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parts = urlsplit(value)
        # Spotify takes plain HTTP for a loopback address alone, and not by the name localhost.
        secure = parts.scheme == "https" and parts.hostname not in (None, "localhost")
        loopback = parts.scheme == "http" and parts.hostname in ("127.0.0.1", "::1")
        plain = not (parts.query or parts.fragment or parts.username)
        if not (secure or loopback) or not plain or parts.path != SPOTIFY_CALLBACK_PATH:
            raise ValueError(
                f"must be https://<host>{SPOTIFY_CALLBACK_PATH}, or locally "
                f"http://127.0.0.1:<port>{SPOTIFY_CALLBACK_PATH}"
            )
        return value

    @model_validator(mode="after")
    def _refuse_dev_user_in_production(self) -> Self:
        """Never serve the passwordless demo login to the public."""
        if self.environment == "production" and self.dev_user is not None:
            raise ValueError("UYECAT_API_DEV_USER must not be set in production")
        return self


class KeycloakSettings(BaseSettings):
    """The realm whose access tokens open the API (``UYECAT_KEYCLOAK_*``).

    Without one no access token is accepted.
    """

    # Public URL of the realm, equal to the `iss` claim.
    issuer: str | None = Field(default=None, pattern=_REALM_URL)
    # URL of the realm on the container network, for the signing keys.
    internal_url: str | None = Field(default=None, pattern=_REALM_URL)
    audience: str = Field(default="uyecat-api", min_length=1)
    client_id: str = Field(default="uyecat", min_length=1)
    timeout: float = Field(default=3.0, gt=0)

    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="UYECAT_KEYCLOAK_",
        env_ignore_empty=True,
        extra="ignore",
        case_sensitive=False,
    )

    @model_validator(mode="after")
    def _both_addresses_or_neither(self) -> Self:
        if (self.issuer is None) is not (self.internal_url is None):
            raise ValueError(
                "set both UYECAT_KEYCLOAK_ISSUER and UYECAT_KEYCLOAK_INTERNAL_URL, or neither"
            )
        return self


class NotifySettings(BaseSettings):
    """Where messages to the user go (``UYECAT_NOTIFY_*``).

    Without the address and the secret of tg-alerter nothing is sent or kept for sending.
    """

    # The base address of the tg-alerter service; messages go to its `POST /messages`.
    url: str | None = Field(default=None, pattern=r"^https?://[^\s?#@]+$")
    # Its `TG_ALERTER_MESSAGES_SECRET`.
    secret: SecretStr | None = Field(default=None, min_length=16)
    # The address of the web client, for the links in messages; without it they have none.
    web_url: str | None = Field(default=None, pattern=r"^https://[^\s?#@]+$")

    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="UYECAT_NOTIFY_",
        env_ignore_empty=True,
        extra="ignore",
        case_sensitive=False,
        hide_input_in_errors=True,
    )

    @property
    def configured(self) -> bool:
        return bool(self.url and self.secret)

    @model_validator(mode="after")
    def _both_or_neither(self) -> Self:
        if (self.url is None) is not (self.secret is None):
            raise ValueError("set both UYECAT_NOTIFY_URL and UYECAT_NOTIFY_SECRET, or neither")
        return self


class Settings(BaseSettings):
    """Root application settings composed of the per-domain sections."""

    api: ApiSettings = Field(default_factory=ApiSettings)
    db: DbSettings = Field(default_factory=DbSettings)
    scrape: ScrapeSettings = Field(default_factory=ScrapeSettings)
    discogs: DiscogsSettings = Field(default_factory=DiscogsSettings)
    bandcamp: BandcampSettings = Field(default_factory=BandcampSettings)
    worker: WorkerSettings = Field(default_factory=WorkerSettings)
    server: ServerSettings = Field(default_factory=ServerSettings)
    keycloak: KeycloakSettings = Field(default_factory=KeycloakSettings)
    notify: NotifySettings = Field(default_factory=NotifySettings)

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


@cache
def get_settings() -> Settings:
    return Settings()


def settings_for_market(market: str | None, settings: Settings | None = None) -> Settings:
    """Return the settings with another market; a blank one means "no market filter"."""
    settings = settings or get_settings()
    # `model_copy` does not run the validator that gives a blank `UYECAT_MARKET` that meaning.
    market = market if market and market.strip() else None
    return settings.model_copy(
        update={"scrape": settings.scrape.model_copy(update={"market": market})}
    )
