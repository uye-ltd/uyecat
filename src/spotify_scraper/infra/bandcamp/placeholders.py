"""Stand-ins for the two Bandcamp ports. They send nothing anywhere and always refuse.

Collection waits for Bandcamp's written permission (``docs/bandcamp.md``). Until then these
are what ``factory.open_bandcamp`` hands out, so a command fails with a clear message before
any request is made and before anything is written.
"""

from spotify_scraper.domain.bandcamp import (
    BandcampAccount,
    BandcampDocument,
    BandcampListingPage,
    BandcampLocator,
    BandcampRelease,
)
from spotify_scraper.infra.bandcamp.errors import BandcampNotImplementedError


class PlaceholderFetcher:
    """Implements ``BandcampFetcher`` by refusing."""

    @property
    def request_count(self) -> int:
        return 0

    def check_ready(self) -> None:
        raise BandcampNotImplementedError

    async def fetch(self, locator: BandcampLocator) -> BandcampDocument:  # noqa: ARG002
        raise BandcampNotImplementedError


class PlaceholderParser:
    """Implements ``BandcampParser`` by refusing."""

    def parse_account(self, document: BandcampDocument) -> BandcampAccount | None:  # noqa: ARG002
        raise BandcampNotImplementedError

    def parse_listing(self, document: BandcampDocument) -> BandcampListingPage:  # noqa: ARG002
        raise BandcampNotImplementedError

    def parse_release(self, document: BandcampDocument) -> BandcampRelease | None:  # noqa: ARG002
        raise BandcampNotImplementedError
