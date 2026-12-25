from datetime import UTC, datetime

from uyecat.domain.errors import (
    NotAuthorizedError,
    QuotaExhaustedError,
    ScraperError,
    unanswered,
)


class DiscogsError(ScraperError):
    """Base class for Discogs API failures."""


class DiscogsAuthError(DiscogsError, NotAuthorizedError):
    """A token is missing where one is required, or Discogs rejected it."""


class DiscogsApiError(DiscogsError):
    """Non-success HTTP response from the API."""

    def __init__(self, status_code: int, message: str, endpoint: str) -> None:
        super().__init__(f"{status_code} {endpoint}: {message}")
        self.status_code = status_code
        self.message = message
        self.endpoint = endpoint
        self.transient = unanswered(status_code)


class DiscogsNotFoundError(DiscogsApiError):
    """The resource does not exist (HTTP 404): never created, deleted, or merged away."""


class DiscogsAuthRejectedError(DiscogsApiError, DiscogsAuthError):
    """Discogs refused the credentials (HTTP 401/403)."""


class DiscogsRateLimitError(DiscogsApiError, QuotaExhaustedError):
    """Throttled past the retries, or for longer than this run will wait (HTTP 429)."""

    def __init__(
        self,
        status_code: int,
        message: str,
        endpoint: str,
        resets_at: datetime | None = None,
    ) -> None:
        DiscogsApiError.__init__(self, status_code, message, endpoint)
        self.resets_at = resets_at or datetime.now(UTC)
