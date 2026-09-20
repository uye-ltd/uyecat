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
    """
