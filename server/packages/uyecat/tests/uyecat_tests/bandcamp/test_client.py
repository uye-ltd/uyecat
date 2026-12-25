"""HTTP transport for Bandcamp: pacing, retries, block and quota mapping."""

import json
from datetime import timedelta

import httpx
import pytest
import respx

from uyecat.domain.errors import (
    BandcampBlockedError,
    BandcampNotFoundError,
    BandcampRedirectError,
    InvalidBandcampUrlError,
    QuotaExhaustedError,
)
from uyecat.infra.bandcamp.client import (
    BandcampHttpClient,
    build_http_client,
)
from uyecat.infra.bandcamp.errors import (
    BandcampHttpError,
    BandcampRateLimitError,
)
from uyecat.infra.bandcamp.trawl import (
    TrawlClient,
    build_trawl_http_client,
)
from uyecat.infra.http.ratelimit import (
    AsyncTokenBucket,
)
from uyecat_tests.bandcamp.conftest import (
    FROZEN_NOW,
)
from uyecat_tests.helpers import (
    make_bandcamp_settings,
)

URL = "https://label.example.com/music"
TRAWL_URL = "http://trawl.example.com:8191/scrape"


class Sleeper:
    def __init__(self) -> None:
        self.delays: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.delays.append(seconds)


class CountingBucket(AsyncTokenBucket):
    def __init__(self) -> None:
        super().__init__(1000.0)
        self.acquired = 0

    async def acquire(self, tokens: float = 1.0) -> None:
        self.acquired += 1
        await super().acquire(tokens)


def make_client(
    sleeper: Sleeper,
    *,
    bucket: AsyncTokenBucket | None = None,
    trawl: TrawlClient | None = None,
    **overrides: object,
) -> BandcampHttpClient:
    settings = make_bandcamp_settings(**overrides)
    return BandcampHttpClient(
        httpx.AsyncClient(timeout=5.0),
        settings,
        bucket=bucket or AsyncTokenBucket(1000.0),
        sleep=sleeper,
        now=lambda: FROZEN_NOW,
        trawl=trawl,
    )


def make_trawl(**overrides: object) -> TrawlClient:
    settings = make_bandcamp_settings(
        trawl_url="http://trawl.example.com:8191",
        trawl_timeout=12.5,
        **overrides,
    )
    return TrawlClient(httpx.AsyncClient(timeout=5.0), settings, now=lambda: FROZEN_NOW)


@respx.mock
async def test_success_returns_the_text_document_and_counts_one_request() -> None:
    sleeper = Sleeper()
    client = make_client(sleeper)
    route = respx.get(URL).mock(
        return_value=httpx.Response(
            200, text="<html>ok</html>", headers={"Content-Type": "text/html; charset=utf-8"}
        )
    )

    document = await client.get(URL, endpoint="listing")

    assert route.call_count == 1
    assert client.request_count == 1
    assert document.body == "<html>ok</html>"
    assert document.content_type == "text/html"
    assert document.url == URL
    assert document.fetched_at == FROZEN_NOW
    assert sleeper.delays == []


@respx.mock
async def test_not_found_is_never_retried() -> None:
    sleeper = Sleeper()
    client = make_client(sleeper)
    route = respx.get(URL).mock(return_value=httpx.Response(404))

    with pytest.raises(BandcampNotFoundError):
        await client.get(URL, endpoint="release")

    assert route.call_count == 1
    assert sleeper.delays == []


@respx.mock
@pytest.mark.parametrize("status", [401, 403, 451])
async def test_refused_access_is_a_block_and_is_not_retried(status: int) -> None:
    sleeper = Sleeper()
    client = make_client(sleeper)
    route = respx.get(URL).mock(return_value=httpx.Response(status))

    with pytest.raises(BandcampBlockedError):
        await client.get(URL, endpoint="release")

    assert route.call_count == 1
    assert sleeper.delays == []


@respx.mock
@pytest.mark.parametrize(
    "body",
    [
        "<title>Just a moment...</title>",
        "<title>Client Challenge</title><script src='/_fs-ch-1T1w/script.js'></script>",
        "Attention Required! | Cloudflare",
        '<html><head><TITLE lang="en">\n  just a  moment...\n</TITLE>',
    ],
)
async def test_a_challenge_page_is_a_block(body: str) -> None:
    sleeper = Sleeper()
    client = make_client(sleeper)
    respx.get(URL).mock(return_value=httpx.Response(200, text=body))

    with pytest.raises(BandcampBlockedError, match="challenge"):
        await client.get(URL)


@respx.mock
@pytest.mark.parametrize(
    "body",
    [
        "<title>Just a Moment... | Some Band</title>",
        "<title>Client Challenge, by Some Band</title>",
        '<title>Five | Band</title><meta property="og:title" content="Just a moment...">',
    ],
)
async def test_a_page_that_merely_names_a_challenge_is_not_a_block(body: str) -> None:
    client = make_client(Sleeper())
    respx.get(URL).mock(return_value=httpx.Response(200, text=body))

    assert (await client.get(URL)).body == body


@respx.mock
async def test_a_short_retry_after_is_waited_out_then_retried() -> None:
    sleeper = Sleeper()
    client = make_client(sleeper)
    route = respx.get(URL).mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "7"}),
            httpx.Response(200, text="ok"),
        ]
    )

    document = await client.get(URL, endpoint="listing")

    assert document.body == "ok"
    assert route.call_count == 2
    assert sleeper.delays == [7.0]


@respx.mock
async def test_repeated_short_retry_after_is_waited_out_beyond_the_retry_count() -> None:
    sleeper = Sleeper()
    client = make_client(sleeper, max_retry_after=300)
    route = respx.get(URL).mock(
        side_effect=[
            *[httpx.Response(429, headers={"Retry-After": "1"}) for _ in range(5)],
            httpx.Response(200, text="ok"),
        ]
    )

    document = await client.get(URL, endpoint="listing")

    assert document.body == "ok"
    assert route.call_count == 6
    assert sleeper.delays == [1.0] * 5


@respx.mock
async def test_rate_limit_wait_budget_is_bounded_by_max_retry_after() -> None:
    sleeper = Sleeper()
    client = make_client(sleeper, max_retry_after=3)
    route = respx.get(URL).mock(return_value=httpx.Response(429, headers={"Retry-After": "2"}))

    with pytest.raises(BandcampRateLimitError):
        await client.get(URL, endpoint="listing")

    assert route.call_count == 2
    assert sleeper.delays == [2.0]


@respx.mock
async def test_a_long_retry_after_stops_as_quota_exhausted() -> None:
    sleeper = Sleeper()
    client = make_client(sleeper, max_retry_after=300)
    route = respx.get(URL).mock(return_value=httpx.Response(429, headers={"Retry-After": "7200"}))

    with pytest.raises(BandcampRateLimitError) as excinfo:
        await client.get(URL, endpoint="release")

    assert isinstance(excinfo.value, QuotaExhaustedError)
    assert excinfo.value.resets_at == FROZEN_NOW + timedelta(hours=2)
    assert route.call_count == 1
    assert sleeper.delays == []


@respx.mock
@pytest.mark.parametrize("retry_after", ["0", "Thu, 01 Jan 2026 00:00:00 GMT", "0.001"])
async def test_a_retry_after_that_waits_for_nothing_uses_up_the_retries(retry_after: str) -> None:
    sleeper = Sleeper()
    client = make_client(sleeper)
    throttled = httpx.Response(429, headers={"Retry-After": retry_after})
    # The success at the end caps the run: an endless retry fails the test instead of hanging it.
    route = respx.get(URL).mock(side_effect=[*[throttled] * 10, httpx.Response(200, text="ok")])

    with pytest.raises(BandcampRateLimitError):
        await client.get(URL, endpoint="listing")

    assert route.call_count == 4
    assert len(sleeper.delays) == 3
    assert all(delay >= 0.5 for delay in sleeper.delays)


@respx.mock
async def test_a_retry_after_date_is_waited_out() -> None:
    sleeper = Sleeper()
    client = make_client(sleeper)
    respx.get(URL).mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "Fri, 02 Jan 2026 03:04:15 GMT"}),
            httpx.Response(200, text="ok"),
        ]
    )

    assert (await client.get(URL)).body == "ok"
    assert sleeper.delays == [10.0]


@respx.mock
async def test_an_unreadable_retry_after_backs_off_like_a_missing_one() -> None:
    sleeper = Sleeper()
    client = make_client(sleeper)
    throttled = httpx.Response(429, headers={"Retry-After": "soon"})
    route = respx.get(URL).mock(side_effect=[*[throttled] * 10, httpx.Response(200, text="ok")])

    with pytest.raises(BandcampRateLimitError):
        await client.get(URL)

    assert route.call_count == 4
    assert len(sleeper.delays) == 3


@respx.mock
async def test_429_without_header_backs_off_and_retries() -> None:
    sleeper = Sleeper()
    client = make_client(sleeper, max_retry_after=300)
    route = respx.get(URL).mock(
        side_effect=[httpx.Response(429), httpx.Response(429), httpx.Response(200, text="ok")]
    )

    document = await client.get(URL)

    assert document.body == "ok"
    assert route.call_count == 3
    assert len(sleeper.delays) == 2


@respx.mock
async def test_5xx_is_retried_then_raised() -> None:
    sleeper = Sleeper()
    client = make_client(sleeper)
    route = respx.get(URL).mock(return_value=httpx.Response(503))

    with pytest.raises(BandcampHttpError) as excinfo:
        await client.get(URL, endpoint="listing")

    assert excinfo.value.status_code == 503
    assert route.call_count == 4
    assert len(sleeper.delays) == 3


@respx.mock
async def test_transport_errors_are_retried_then_raised() -> None:
    sleeper = Sleeper()
    client = make_client(sleeper)
    route = respx.get(URL).mock(side_effect=httpx.ConnectError("boom"))

    with pytest.raises(BandcampHttpError, match="transport retries exhausted"):
        await client.get(URL, endpoint="listing")

    assert route.call_count == 4


@respx.mock
async def test_other_4xx_errors_are_not_retried() -> None:
    sleeper = Sleeper()
    client = make_client(sleeper)
    route = respx.get(URL).mock(return_value=httpx.Response(400))

    with pytest.raises(BandcampHttpError) as excinfo:
        await client.get(URL)

    assert excinfo.value.status_code == 400
    assert route.call_count == 1


async def test_a_url_httpx_cannot_read_is_an_invalid_url_and_is_not_retried() -> None:
    sleeper = Sleeper()
    client = make_client(sleeper)

    with pytest.raises(InvalidBandcampUrlError):
        await client.get("https://a.test:abc/", endpoint="release")

    assert sleeper.delays == []


def redirect(location: str) -> httpx.Response:
    return httpx.Response(303, headers={"Location": location})


@respx.mock
async def test_every_redirect_hop_is_paced_and_counted() -> None:
    bucket = CountingBucket()
    client = make_client(Sleeper(), bucket=bucket)
    respx.get(URL).mock(return_value=redirect("https://own.example.com/music"))
    respx.get("https://own.example.com/music").mock(return_value=redirect("/album/one"))
    respx.get("https://own.example.com/album/one").mock(return_value=httpx.Response(200, text="ok"))

    document = await client.get(URL, endpoint="listing")

    assert document.url == "https://own.example.com/album/one"
    assert document.body == "ok"
    assert (client.request_count, bucket.acquired) == (3, 3)


@respx.mock
async def test_a_redirect_loop_is_an_error_and_is_not_retried() -> None:
    sleeper = Sleeper()
    client = make_client(sleeper)
    there = respx.get(URL).mock(return_value=redirect("https://own.example.com/music"))
    back = respx.get("https://own.example.com/music").mock(return_value=redirect(URL))

    with pytest.raises(BandcampRedirectError, match=f"{URL} redirects in a loop"):
        await client.get(URL, endpoint="listing")

    assert (there.call_count, back.call_count) == (1, 1)
    assert client.request_count == 2
    assert sleeper.delays == []


@respx.mock
@pytest.mark.parametrize("hops", [5, 6])
async def test_a_chain_of_redirects_is_followed_for_five_hops_only(hops: int) -> None:
    client = make_client(Sleeper())
    respx.get(URL).mock(return_value=redirect("/hop/1"))
    for i in range(1, hops):
        respx.get(f"https://label.example.com/hop/{i}").mock(return_value=redirect(f"/hop/{i + 1}"))
    respx.get(f"https://label.example.com/hop/{hops}").mock(
        return_value=httpx.Response(200, text="ok")
    )

    if hops > 5:
        with pytest.raises(BandcampRedirectError):
            await client.get(URL, endpoint="listing")
    else:
        assert (await client.get(URL, endpoint="listing")).body == "ok"

    assert client.request_count == 6


@respx.mock
@pytest.mark.parametrize("refusal", [403, "challenge"])
async def test_a_blocked_request_falls_back_to_trawl(refusal: int | str) -> None:
    if isinstance(refusal, str):
        direct = httpx.Response(200, text="<title>Just a moment...</title>")
    else:
        direct = httpx.Response(refusal)
    respx.get(URL).mock(return_value=direct)
    trawl_route = respx.post("http://trawl.example.com:8191/scrape").mock(
        return_value=httpx.Response(
            200,
            json={
                "url": "https://label.example.com/music",
                "html": "<html>via trawl</html>",
                "statusCode": 200,
                "contentType": "text/html; charset=utf-8",
            },
        )
    )
    trawl = make_trawl()
    client = make_client(Sleeper(), trawl=trawl)
    try:
        document = await client.get(URL, endpoint="listing")
    finally:
        await trawl._http.aclose()

    assert document.body == "<html>via trawl</html>"
    assert document.url == URL
    assert document.content_type == "text/html"
    assert document.fetched_at == FROZEN_NOW
    assert client.request_count == 2
    payload = json.loads(trawl_route.calls.last.request.content)
    assert payload == {
        "url": URL,
        "maxTimeout": 12500,
        "solveEmbeddedCaptchas": False,
        "cookies": [{"name": "identity", "value": "", "domain": "bandcamp.com", "path": "/search"}],
    }


@respx.mock
async def test_a_successful_direct_request_does_not_call_trawl() -> None:
    respx.get(URL).mock(return_value=httpx.Response(200, text="<html>direct</html>"))
    trawl_route = respx.post("http://trawl.example.com:8191/scrape").mock(
        return_value=httpx.Response(500)
    )
    trawl = make_trawl()
    client = make_client(Sleeper(), trawl=trawl)
    try:
        document = await client.get(URL, endpoint="listing")
    finally:
        await trawl._http.aclose()

    assert document.body == "<html>direct</html>"
    assert trawl_route.call_count == 0
    assert client.request_count == 1


@respx.mock
async def test_a_failed_trawl_fallback_reports_its_error() -> None:
    respx.get(URL).mock(return_value=httpx.Response(403))
    respx.post("http://trawl.example.com:8191/scrape").mock(
        return_value=httpx.Response(500, json={"error": "All tiers exhausted"})
    )
    trawl = make_trawl()
    client = make_client(Sleeper(), trawl=trawl)
    try:
        with pytest.raises(BandcampHttpError, match="All tiers exhausted") as excinfo:
            await client.get(URL, endpoint="listing")
    finally:
        await trawl._http.aclose()

    assert excinfo.value.status_code == 500


def test_http_client_uses_the_configured_timeout_and_accepts_html() -> None:
    http = build_http_client(make_bandcamp_settings(timeout=12.5))

    assert http.timeout.read == 12.5
    assert not http.follow_redirects  # the client follows them itself, paced
    assert "text/html" in http.headers["Accept"]


def test_default_user_agent_is_browser_like_and_override_is_honoured() -> None:
    default = build_http_client(make_bandcamp_settings())
    assert default.headers["User-Agent"].startswith("Mozilla/5.0")
    custom = build_http_client(make_bandcamp_settings(user_agent="agent/1"))
    assert custom.headers["User-Agent"] == "agent/1"


@respx.mock
@pytest.mark.parametrize(
    "cookies",
    ["cart=abc; theme=dark", {"cart": "abc", "theme": "dark"}],
)
async def test_cookies_and_browser_agent_survive_the_own_domain_redirect(
    cookies: str | dict[str, str],
) -> None:
    http = build_http_client(make_bandcamp_settings(cookies=cookies))
    client = BandcampHttpClient(
        http,
        make_bandcamp_settings(cookies=cookies),
        bucket=AsyncTokenBucket(1000.0),
        sleep=Sleeper(),
    )
    own = "https://wrwtfww.com/music"
    canonical = "https://wereleasewhateverthefuckwewantrecords.bandcamp.com/music"
    respx.get(own).mock(return_value=redirect(canonical))
    canonical_route = respx.get(canonical).mock(return_value=httpx.Response(200, text="ok"))

    try:
        document = await client.get(own, endpoint="listing")
    finally:
        await http.aclose()

    assert document.url == canonical
    assert document.body == "ok"
    request = canonical_route.calls.last.request
    assert request.headers["User-Agent"].startswith("Mozilla/5.0")
    assert "cart=abc" in request.headers["Cookie"]


@respx.mock
async def test_trawl_is_given_the_configured_cookies_scoped_to_bandcamp() -> None:
    respx.get(URL).mock(
        return_value=httpx.Response(403, headers={"Set-Cookie": "challenge=1; Path=/"})
    )
    route = respx.post(TRAWL_URL).mock(return_value=httpx.Response(200, json={"html": "ok"}))
    client = make_client(Sleeper(), trawl=make_trawl(cookies="cart=abc; identity=me"))

    await client.get(URL, endpoint="listing")

    body = json.loads(route.calls.last.request.content)
    assert "headers" not in body
    assert sorted(body["cookies"], key=lambda cookie: cookie["name"]) == [
        {"name": "cart", "value": "abc", "domain": ".bandcamp.com", "path": "/"},
        {"name": "identity", "value": "me", "domain": ".bandcamp.com", "path": "/"},
    ]


@respx.mock
@pytest.mark.parametrize(
    ("answer", "error", "message"),
    [
        ({"html": "<title>Client Challenge</title>"}, BandcampBlockedError, "challenge"),
        ({"html": "", "statusCode": 404}, BandcampNotFoundError, "404"),
        ({"html": "", "statusCode": 410}, BandcampNotFoundError, "410"),
        ({"html": "", "statusCode": 403}, BandcampBlockedError, "403"),
        ({"html": "", "statusCode": 500}, BandcampHttpError, "target returned an error"),
        ({"statusCode": 200}, BandcampHttpError, "no page HTML"),
        ("not json", BandcampHttpError, "non-JSON"),
        (httpx.ConnectError("boom"), BandcampHttpError, "TRAWL transport failed"),
    ],
)
async def test_what_trawl_cannot_deliver_is_an_error(
    answer: dict[str, object] | str | Exception, error: type[Exception], message: str
) -> None:
    respx.get(URL).mock(return_value=httpx.Response(403))
    route = respx.post(TRAWL_URL)
    if isinstance(answer, Exception):
        route.mock(side_effect=answer)
    elif isinstance(answer, str):
        route.mock(return_value=httpx.Response(200, text=answer))
    else:
        route.mock(return_value=httpx.Response(200, json=answer))
    client = make_client(Sleeper(), trawl=make_trawl())

    with pytest.raises(error, match=message):
        await client.get(URL, endpoint="listing")

    assert route.call_count == 1


async def test_a_trawl_url_httpx_cannot_read_is_an_error() -> None:
    settings = make_bandcamp_settings(trawl_url="http://trawl.example.com:abc")
    async with build_trawl_http_client(settings) as http:
        with pytest.raises(BandcampHttpError, match="TRAWL transport failed"):
            await TrawlClient(http, settings).scrape(URL)


async def test_the_trawl_http_client_outlasts_the_budget_given_to_trawl() -> None:
    async with build_trawl_http_client(make_bandcamp_settings(trawl_timeout=12.5)) as http:
        assert http.timeout.read == 22.5


@respx.mock
async def test_cookies_are_never_sent_to_a_foreign_host() -> None:
    settings = make_bandcamp_settings(cookies="cart=abc; identity=me")
    hops = [
        respx.get("https://label.bandcamp.com/music").mock(
            return_value=redirect("https://foreign.example.com/music")
        ),
        respx.get("https://foreign.example.com/music").mock(
            return_value=redirect("https://evilbandcamp.com/search")
        ),
        respx.get("https://evilbandcamp.com/search").mock(return_value=httpx.Response(200)),
    ]
    async with build_http_client(settings) as http:
        client = BandcampHttpClient(http, settings, bucket=AsyncTokenBucket(1000.0))
        await client.get("https://label.bandcamp.com/music")

    own, *foreign = (hop.calls.last.request for hop in hops)
    assert "cart=abc" in own.headers["Cookie"]
    assert all("Cookie" not in request.headers for request in foreign)
