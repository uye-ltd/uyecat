"""The Bandcamp fetcher: locator to URL, and the factory wiring."""

import httpx
import pytest
import respx

from uyecat.domain.bandcamp import (
    BandcampDocumentKind,
    BandcampEntityType,
    BandcampLocator,
)
from uyecat.domain.bandcamp_ports import (
    BandcampFetcher,
    BandcampParser,
)
from uyecat.domain.errors import (
    BandcampError,
    InvalidBandcampUrlError,
)
from uyecat.infra.bandcamp.client import (
    BandcampHttpClient,
    build_http_client,
)
from uyecat.infra.bandcamp.factory import (
    open_bandcamp,
)
from uyecat.infra.bandcamp.fetcher import (
    HttpBandcampFetcher,
    listing_url,
)
from uyecat.infra.bandcamp.parser import (
    HtmlBandcampParser,
)
from uyecat.infra.bandcamp.trawl import (
    TrawlClient,
)
from uyecat.infra.http.ratelimit import (
    AsyncTokenBucket,
)
from uyecat_tests.bandcamp.conftest import (
    load,
)
from uyecat_tests.helpers import (
    make_bandcamp_settings,
)


class NoSleep:
    async def __call__(self, seconds: float) -> None:
        del seconds


def fetcher(**overrides: object) -> HttpBandcampFetcher:
    settings = make_bandcamp_settings(**overrides)
    client = BandcampHttpClient(
        build_http_client(settings),
        settings,
        bucket=AsyncTokenBucket(1000.0),
        sleep=NoSleep(),
    )
    return HttpBandcampFetcher(client)


@pytest.mark.parametrize(
    ("url", "page", "expected"),
    [
        ("https://label.example.com", 1, "https://label.example.com/music"),
        ("https://label.example.com/", 1, "https://label.example.com/music"),
        ("https://label.example.com/music", 1, "https://label.example.com/music"),
        ("https://label.example.com/music?from=x", 2, "https://label.example.com/music?page=2"),
        ("https://label.example.com/music?filter_band=123", 1, "https://label.example.com/music"),
        ("https://label.example.com/band?page=4", 1, "https://label.example.com/music"),
        ("https://label.example.com/album/five", 1, "https://label.example.com/music"),
        ("https://label.example.com/music/", 2, "https://label.example.com/music?page=2"),
    ],
)
def test_listing_url_points_at_the_music_page_and_page_number(
    url: str, page: int, expected: str
) -> None:
    assert listing_url(url, page) == expected


@respx.mock
async def test_account_locators_fetch_the_music_page_and_release_locators_their_url() -> None:
    respx.get("https://account.example.com/music").mock(
        return_value=httpx.Response(200, text=load("account"))
    )
    route_release = respx.get("https://label.example.com/album/five").mock(
        return_value=httpx.Response(200, text=load("album"))
    )
    fetch = fetcher()

    account = await fetch.fetch(
        BandcampLocator(BandcampDocumentKind.account, "https://account.example.com")
    )
    release = await fetch.fetch(
        BandcampLocator(BandcampDocumentKind.release, "https://label.example.com/album/five")
    )

    assert route_release.call_count == 1
    assert fetch.request_count == 2
    fetch.check_ready()
    assert account.url == "https://account.example.com/music"
    assert release.url == "https://label.example.com/album/five"


@respx.mock
async def test_listing_locator_requests_the_music_page_with_page_number() -> None:
    route = respx.get("https://label.example.com/music?page=2").mock(
        return_value=httpx.Response(200, text=load("listing"))
    )
    fetch = fetcher()

    document = await fetch.fetch(
        BandcampLocator(
            BandcampDocumentKind.listing,
            "https://label.example.com",
            page=2,
            account_id=100,
        )
    )

    assert route.call_count == 1
    assert document.body == load("listing")


@respx.mock
@pytest.mark.parametrize(
    ("kind", "expected_filter"),
    [
        (None, None),
        (BandcampEntityType.account, "b"),
        (BandcampEntityType.album, "a"),
        (BandcampEntityType.track, "t"),
    ],
)
async def test_search_reads_the_filtered_html_page_with_the_identity_cookie(
    kind: BandcampEntityType | None, expected_filter: str | None
) -> None:
    route = respx.get(host="bandcamp.com", path="/search").mock(
        return_value=httpx.Response(
            200,
            text="<html>results</html>",
            headers={"Content-Type": "text/html; charset=utf-8"},
        )
    )
    fetch = fetcher()

    document = await fetch.search("Benedict Drew", kind=kind)

    assert document.content_type == "text/html"
    request = route.calls.last.request
    assert request.url.params["q"] == "Benedict Drew"
    assert request.url.params.get("item_type") == expected_filter
    assert "page" not in request.url.params
    assert request.headers["Cookie"] == "identity="


@respx.mock
@pytest.mark.parametrize(
    ("cookies", "expected"),
    [
        ("cart=abc", ["cart=abc", "identity="]),
        ("cart=abc; identity=me", ["cart=abc", "identity=me"]),
    ],
)
async def test_search_sends_the_configured_cookies_and_one_identity(
    cookies: str, expected: list[str]
) -> None:
    route = respx.get(host="bandcamp.com", path="/search").mock(return_value=httpx.Response(200))

    await fetcher(cookies=cookies).search("Benedict Drew")

    sent = route.calls.last.request.headers["Cookie"].split("; ")
    assert sorted(sent) == expected


@respx.mock
async def test_the_account_page_serves_the_first_listing_page_exactly_once() -> None:
    route = respx.get("https://label.example.com/music").mock(
        return_value=httpx.Response(200, text="ok")
    )
    fetch = fetcher()
    home = "https://label.example.com"

    account = await fetch.fetch(BandcampLocator(BandcampDocumentKind.account, home))
    reused = await fetch.fetch(BandcampLocator(BandcampDocumentKind.listing, home))

    assert reused is account
    assert (route.call_count, fetch.request_count) == (1, 1)

    await fetch.fetch(BandcampLocator(BandcampDocumentKind.listing, home))

    assert route.call_count == 2


@respx.mock
async def test_search_requests_the_page_number() -> None:
    route = respx.get(host="bandcamp.com", path="/search").mock(
        return_value=httpx.Response(200, text="<html></html>")
    )
    fetch = fetcher()

    await fetch.search("Benedict Drew", kind=BandcampEntityType.album, page=3)

    assert route.calls.last.request.url.params["page"] == "3"


async def test_empty_search_query_is_refused() -> None:
    fetch = fetcher()

    with pytest.raises(BandcampError, match="empty"):
        await fetch.search("   ")

    assert fetch.request_count == 0


@pytest.mark.parametrize("url", ["not a url", "https://[x/album/1"])
@pytest.mark.parametrize("kind", list(BandcampDocumentKind))
async def test_invalid_urls_are_refused_before_any_request(
    kind: BandcampDocumentKind, url: str
) -> None:
    fetch = fetcher()

    with pytest.raises(InvalidBandcampUrlError):
        await fetch.fetch(BandcampLocator(kind, url))

    assert fetch.request_count == 0


async def test_factory_returns_real_ports_and_closes_its_http_client() -> None:
    async with open_bandcamp(make_bandcamp_settings()) as (fetcher_port, parser_port):
        assert isinstance(fetcher_port, HttpBandcampFetcher)
        assert isinstance(parser_port, HtmlBandcampParser)
        fetcher_contract: BandcampFetcher = fetcher_port
        parser_contract: BandcampParser = parser_port
        assert fetcher_contract is fetcher_port
        assert parser_contract is parser_port
        assert fetcher_port._client._trawl is None
        http = fetcher_port._client._http
        assert not http.is_closed

    assert http.is_closed


async def test_factory_wires_trawl_only_when_a_url_is_configured() -> None:
    settings = make_bandcamp_settings(trawl_url="http://trawl.example.com:8191")
    async with open_bandcamp(settings) as (fetcher_port, _):
        assert isinstance(fetcher_port, HttpBandcampFetcher)
        trawl = fetcher_port._client._trawl
        assert isinstance(trawl, TrawlClient)
        assert trawl.endpoint == "http://trawl.example.com:8191/scrape"
        trawl_http = trawl._http
        assert not trawl_http.is_closed

    assert trawl_http.is_closed
