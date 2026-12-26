from datetime import UTC, datetime


class ScraperError(Exception):
    """Base class for all application-level failures."""

    # Whether trying again later may help although nobody has changed anything: the network, the
    # other side or the database was away. A spent quota is not marked, it has its own time.
    transient = False


def unanswered(status: int) -> bool:
    """Whether an HTTP status says nothing about the request: a 5xx, or 0 for no answer at all."""
    return status == 0 or status >= 500  # noqa: PLR2004


class InvalidArtistRefError(ScraperError):
    """The supplied artist reference is not a Spotify ID, URL, URI or usable name."""


class ArtistNotFoundError(ScraperError):
    """No artist matches the supplied reference."""


class PlaylistUnavailableError(ScraperError):
    """The source will not hand over this playlist's items; others may still be readable."""


class CatalogUnavailableError(ScraperError):
    """The catalog source could not be reached or refused the request."""


class NotAuthorizedError(ScraperError):
    """The source did not accept our credentials, so no request of this run can succeed."""


class DatabaseUnavailableError(ScraperError):
    """The database refused the connection, or dropped it."""

    transient = True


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


class BandcampError(ScraperError):
    """Base class for failures of a Bandcamp fetcher or parser implementation."""


class InvalidBandcampUrlError(BandcampError):
    """The URL of an account or release is not one of a public web page that may be asked for."""


class BandcampNotFoundError(BandcampError):
    """The fetcher found nothing at the locator (the equivalent of HTTP 404).

    For a release this means deleted, hidden or moved, and the run records it as gone and
    carries on. For an account it ends the run, because there is nothing to walk.
    """


class BandcampBlockedError(BandcampError):
    """The source refused access: forbidden, challenged, or otherwise turning the client away.

    The direct request is never retried. An explicitly configured TRAWL fallback may be tried
    instead; without one the use case stops at once, keeps what was already committed, and
    reports ``failed`` so that an operator looks at it.
    """


class BandcampRedirectError(BandcampError):
    """The source redirects a URL in a loop or too many times, so there is nothing to read.

    The site's stable answer for that URL, not a sign of a broken network.
    """


class BandcampParseError(BandcampError):
    """A document was fetched but is not something the parser can read at all."""


class CatalogBuildError(ScraperError):
    """The catalog was not rebuilt; the previous one is intact."""


class CatalogBusyError(CatalogBuildError):
    """Another build is running."""


class CatalogBuildStoppedError(CatalogBuildError):
    """The build was asked to stop."""


class InvalidSourceKeyError(ScraperError):
    """The text is not a ``source:key`` of the kind it was given for."""


class UnknownSourceKeyError(ScraperError):
    """The key is well formed, but nothing stored has it."""
