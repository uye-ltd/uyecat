from datetime import UTC, datetime

from uyecat.domain.errors import (
    BandcampError,
    QuotaExhaustedError,
    unanswered,
)

BLOCKED_STATUS = frozenset({401, 403, 451})
NOT_FOUND_STATUS = frozenset({404, 410})


class BandcampHttpError(BandcampError):
    """A non-success HTTP response that is not a not-found, block or quota refusal."""

    def __init__(self, status_code: int, message: str, endpoint: str = "") -> None:
        text = f"{status_code} {endpoint}: {message}" if endpoint else f"{status_code}: {message}"
        super().__init__(text)
        self.status_code = status_code
        self.message = message
        self.endpoint = endpoint
        self.transient = unanswered(status_code)


class BandcampRateLimitError(BandcampError, QuotaExhaustedError):
    """HTTP 429 for longer than this run will wait, or retried to exhaustion."""

    def __init__(
        self,
        message: str,
        endpoint: str = "",
        resets_at: datetime | None = None,
    ) -> None:
        BandcampError.__init__(self, message)
        self.endpoint = endpoint
        self.resets_at = resets_at or datetime.now(UTC)
