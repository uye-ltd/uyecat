from spotify_scraper.domain.errors import BandcampError

NOT_IMPLEMENTED_MESSAGE = (
    "Bandcamp collection is not available: it awaits Bandcamp's permission, so no fetcher or "
    "parser is installed and nothing was requested or stored. Once collection is permitted, "
    "implement the BandcampFetcher and BandcampParser ports "
    "(spotify_scraper.domain.bandcamp_ports) and plug them in at "
    "spotify_scraper.infra.bandcamp.factory.open_bandcamp; see docs/bandcamp.md."
)


class BandcampNotImplementedError(BandcampError):
    """Raised by the placeholder fetcher and parser: there is no implementation to run."""

    def __init__(self, message: str = NOT_IMPLEMENTED_MESSAGE) -> None:
        super().__init__(message)
