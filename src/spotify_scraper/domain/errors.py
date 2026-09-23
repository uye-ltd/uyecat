from datetime import UTC, datetime


class ScraperError(Exception):
    """Base class for all application-level failures."""


class InvalidArtistRefError(ScraperError):
    """The supplied artist reference is not a Spotify ID, URL, URI or usable name."""


class ArtistNotFoundError(ScraperError):
    """No artist matches the supplied reference."""


class CatalogUnavailableError(ScraperError):
    """The catalog source could not be reached or refused the request."""


class QuotaExhaustedError(ScraperError):
    """The source is throttling for longer than this run is willing to wait.

    Distinct from a failure: nothing is wrong with the request or the stored work, the
    allowance is simply spent. A use case treats it as a reason to stop, not to fail.

    ``resets_at`` is the only answer to "when can I run again", and it is only ever known
    from a refusal — no endpoint reports an allowance — so it is carried here rather than
    buried in the message.
    """

    def __init__(
        self,
        message: str,
        endpoint: str = "",
        resets_at: datetime | None = None,
    ) -> None:
        # Defaulted because subclasses sit in a diamond: a cooperative ``super().__init__``
        # from the other base passes the message alone. Unknown means "cannot say", which
        # reads as already elapsed rather than as a block with no end.
        super().__init__(message)
        self.endpoint = endpoint
        self.resets_at = resets_at or datetime.now(UTC)
