"""Settings of the sources. The database and the CLI are configured by whoever uses them."""

import json
from typing import Annotated

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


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
    # cut request volume by over 10x, and they still answer for this app. On by default; the gateway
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


DISCOGS_RATE = 60


class DiscogsSettings(BaseSettings):
    """Discogs API client settings (``UYECAT_DISCOGS_*``)."""

    token: SecretStr = SecretStr("")
    base_url: str = "https://api.discogs.com"
    # What Discogs allows with a token. Without one it refuses every request.
    requests_per_minute: int = Field(default=DISCOGS_RATE, ge=1)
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
            return DISCOGS_RATE
        return value

    @property
    def has_token(self) -> bool:
        return bool(self.token.get_secret_value().strip())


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
