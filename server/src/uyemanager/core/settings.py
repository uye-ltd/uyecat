from collections.abc import Iterable
from functools import cache
from pathlib import Path
from tempfile import gettempdir
from typing import Annotated

from pydantic import Field, SecretStr, field_validator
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


class Settings(BaseSettings):
    """Root application settings composed of the per-domain sections."""

    api: ApiSettings = Field(default_factory=ApiSettings)
    db: DbSettings = Field(default_factory=DbSettings)
    scrape: ScrapeSettings = Field(default_factory=ScrapeSettings)
    discogs: DiscogsSettings = Field(default_factory=DiscogsSettings)
    bandcamp: BandcampSettings = Field(default_factory=BandcampSettings)
    worker: WorkerSettings = Field(default_factory=WorkerSettings)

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
