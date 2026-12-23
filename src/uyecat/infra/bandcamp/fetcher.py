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

SEARCH_URL = "https://bandcamp.com/api/bcsearch_public_api/1/autocomplete_elastic"
_SEARCH_FILTERS = {
    BandcampEntityType.account: "b",
    BandcampEntityType.album: "a",
    BandcampEntityType.track: "t",
}


def _validated(url: str) -> str:
    host_of(url)
    return url.strip()


def listing_url(url: str, page: int) -> str:
    """Turn an account or arbitrary locator URL into the account's ``/music`` page."""
    base = _validated(url)
    parts = urlsplit(base)
    path = parts.path.rstrip("/")
    if not path.endswith("/music"):
        path = f"{path}/music" if path else "/music"
    query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key != "page"
    ]
    if page > 1:
        query.append(("page", str(page)))
    return urlunsplit((parts.scheme, parts.netloc, path, urlencode(query), ""))


class HttpBandcampFetcher:
    """Fetches Bandcamp pages; the parser gives them meaning."""

    def __init__(self, client: BandcampHttpClient) -> None:
        self._client = client

    @property
    def request_count(self) -> int:
        return self._client.request_count

    def check_ready(self) -> None:
        """Nothing is required beyond the HTTP client the factory built."""

    async def fetch(self, locator: BandcampLocator) -> BandcampDocument:
        if locator.kind is BandcampDocumentKind.listing:
            url = listing_url(locator.url, locator.page)
        elif locator.kind is BandcampDocumentKind.account:
            # The home page may be set to one of the albums, /music is the account's own.
            url = listing_url(locator.url, 1)
        else:
            url = _validated(locator.url)
        return await self._client.get(url, endpoint=locator.kind.value)

    async def search(
        self, query: str, *, kind: BandcampEntityType | None = None
    ) -> BandcampDocument:
        text = query.strip()
        if not text:
            raise BandcampError("Bandcamp search query is empty")
        payload = {
            "search_text": text,
            "search_filter": _SEARCH_FILTERS.get(kind, "") if kind is not None else "",
            "full_page": True,
            "fan_id": None,
        }
        return await self._client.post_json(SEARCH_URL, payload, endpoint="search")
