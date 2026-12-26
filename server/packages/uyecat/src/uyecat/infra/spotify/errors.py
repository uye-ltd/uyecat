from datetime import UTC, datetime

from uyecat.domain.errors import (
    NotAuthorizedError,
    QuotaExhaustedError,
    ScraperError,
    unanswered,
)


class SpotifyError(ScraperError):
    """Base class for Spotify Web API failures."""


class SpotifyAuthError(SpotifyError, NotAuthorizedError):
    """Token acquisition failed or credentials are missing."""

    def __init__(self, message: str, *, transient: bool = False) -> None:
        super().__init__(message)
        self.transient = transient


class SpotifyRenewalError(SpotifyAuthError):
    """Spotify refused to renew the stored login: only a new one helps."""


class SpotifyUndocumentedError(SpotifyError):
    """A request was refused because the OpenAPI schema does not describe it."""


class SpotifyApiError(SpotifyError):
    """Non-success HTTP response from the Web API."""

    def __init__(self, status_code: int, message: str, endpoint: str) -> None:
        super().__init__(f"{status_code} {endpoint}: {message}")
        self.status_code = status_code
        self.message = message
        self.endpoint = endpoint
        self.transient = unanswered(status_code)


class SpotifyNotFoundError(SpotifyApiError):
    """The requested resource does not exist (HTTP 404)."""


class SpotifyRateLimitError(SpotifyApiError, QuotaExhaustedError):
    """Rate limit exhausted after the configured number of retries (HTTP 429)."""

    def __init__(
        self,
        status_code: int,
        message: str,
        endpoint: str,
        resets_at: datetime | None = None,
    ) -> None:
        SpotifyApiError.__init__(self, status_code, message, endpoint)
        # Unknown when the refusal carried no Retry-After; treat that as "already over",
        # since the only honest thing to report is that we cannot say.
        self.resets_at = resets_at or datetime.now(UTC)


class SpotifyEndpointRetiredError(SpotifyApiError):
    """A deprecated endpoint is no longer available to this app (HTTP 403/410)."""
