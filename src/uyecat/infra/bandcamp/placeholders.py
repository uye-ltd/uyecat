"""Stand-ins for the two Bandcamp ports. They send nothing anywhere and always refuse.

They remain as a fallback for a run with no implementation plugged in, so a command fails
with a clear message before any request is made and before anything is written. The
production wiring lives in ``factory.open_bandcamp``.
"""

from uyecat.domain.bandcamp import (
    BandcampAccount,
    BandcampDocument,
    BandcampEntityType,
    BandcampListingPage,
    BandcampLocator,
    BandcampRelease,
    BandcampSearchHit,
)
from uyecat.infra.bandcamp.errors import BandcampNotImplementedError


class PlaceholderFetcher:
    """Implements ``BandcampFetcher`` by refusing."""

    @property
    def request_count(self) -> int:
        return 0

    def check_ready(self) -> None:
        raise BandcampNotImplementedError

    async def fetch(self, locator: BandcampLocator) -> BandcampDocument:  # noqa: ARG002
        raise BandcampNotImplementedError

    async def search(
        self, query: str, *, kind: BandcampEntityType | None = None
    ) -> BandcampDocument:
        del query, kind
        raise BandcampNotImplementedError


class PlaceholderParser:
    """Implements ``BandcampParser`` by refusing."""

    def parse_account(self, document: BandcampDocument) -> BandcampAccount | None:  # noqa: ARG002
        raise BandcampNotImplementedError

    def parse_listing(self, document: BandcampDocument) -> BandcampListingPage:  # noqa: ARG002
        raise BandcampNotImplementedError

    def parse_release(self, document: BandcampDocument) -> BandcampRelease | None:  # noqa: ARG002
        raise BandcampNotImplementedError

    def parse_search(self, document: BandcampDocument) -> tuple[BandcampSearchHit, ...]:  # noqa: ARG002
        raise BandcampNotImplementedError
