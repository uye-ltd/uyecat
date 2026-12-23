"""Transport for the ``BandcampFetcher`` port."""

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from uyecat.domain.bandcamp import (
    BandcampDocument,
    BandcampDocumentKind,
    BandcampEntityType,
    BandcampLocator,
    host_of,
)
from uyecat.domain.errors import BandcampError
from uyecat.infra.bandcamp.client import BandcampHttpClient

SEARCH_URL = "https://bandcamp.com/search"
_SEARCH_FILTERS = {
    BandcampEntityType.account: "b",
    BandcampEntityType.album: "a",
    BandcampEntityType.track: "t",
}


def _validated(url: str) -> str:
    host_of(url)
    return url.strip()


def listing_url(url: str, page: int) -> str:
    """Turn any URL of an account into its ``/music`` page: an account is a whole host."""
    parts = urlsplit(_validated(url))
    query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key != "page"
    ]
    if page > 1:
        query.append(("page", str(page)))
    return urlunsplit((parts.scheme, parts.netloc, "/music", urlencode(query), ""))


class HttpBandcampFetcher:
    """Fetches Bandcamp pages; the parser gives them meaning."""

    def __init__(self, client: BandcampHttpClient) -> None:
        self._client = client
        # The last account page read, by URL: the first listing page is the same one.
        self._account_page: tuple[str, BandcampDocument] | None = None

    @property
    def request_count(self) -> int:
        return self._client.request_count

    def check_ready(self) -> None:
        """Nothing is required beyond the HTTP client the factory built."""

    async def fetch(self, locator: BandcampLocator) -> BandcampDocument:
        if locator.kind is BandcampDocumentKind.listing:
            url = listing_url(locator.url, locator.page)
            remembered = self._account_page
            if remembered is not None and remembered[0] == url:
                self._account_page = None
                return remembered[1]
        elif locator.kind is BandcampDocumentKind.account:
            # The home page may be set to one of the albums, /music is the account's own.
            url = listing_url(locator.url, 1)
        else:
            url = _validated(locator.url)
        document = await self._client.get(url, endpoint=locator.kind.value)
        if locator.kind is BandcampDocumentKind.account:
            self._account_page = (url, document)
        return document

    async def search(
        self,
        query: str,
        *,
        kind: BandcampEntityType | None = None,
        page: int = 1,
    ) -> BandcampDocument:
        text = query.strip()
        if not text:
            raise BandcampError("Bandcamp search query is empty")
        params: list[tuple[str, str]] = [("q", text)]
        if kind is not None:
            params.append(("item_type", _SEARCH_FILTERS[kind]))
        if page > 1:
            params.append(("page", str(page)))
        url = f"{SEARCH_URL}?{urlencode(params)}"
        return await self._client.get(url, endpoint="search")
