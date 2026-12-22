from datetime import UTC, datetime

from uyecat.domain.errors import BandcampError, QuotaExhaustedError

NOT_IMPLEMENTED_MESSAGE = (
    "Bandcamp collection is not available: no fetcher or parser is installed, so nothing was "
    "requested or stored. Implement the BandcampFetcher and BandcampParser ports "
    "(uyecat.domain.bandcamp_ports) and plug them in at "
    "uyecat.infra.bandcamp.factory.open_bandcamp; see docs/bandcamp.md."
)


class BandcampNotImplementedError(BandcampError):
    """Raised by the placeholder fetcher and parser: there is no implementation to run."""

    def __init__(self, message: str = NOT_IMPLEMENTED_MESSAGE) -> None:
        super().__init__(message)


class BandcampHttpError(BandcampError):
    """A non-success HTTP response that is not a not-found, block or quota refusal."""

    def __init__(self, status_code: int, message: str, endpoint: str = "") -> None:
        text = f"{status_code} {endpoint}: {message}" if endpoint else f"{status_code}: {message}"
        super().__init__(text)
        self.status_code = status_code
        self.message = message
        self.endpoint = endpoint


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
