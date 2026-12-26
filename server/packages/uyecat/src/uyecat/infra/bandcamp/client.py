"""HTTP transport for Bandcamp pages: pacing, retries and refusal mapping."""

import asyncio
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime

import httpx
import structlog

from uyecat.domain.bandcamp import (
    BandcampDocument,
)
from uyecat.domain.errors import (
    BandcampBlockedError,
    BandcampNotFoundError,
    BandcampRedirectError,
    InvalidBandcampUrlError,
)
from uyecat.infra.bandcamp.cookies import (
    build_cookies,
)
from uyecat.infra.bandcamp.errors import (
    BLOCKED_STATUS,
    NOT_FOUND_STATUS,
    BandcampHttpError,
    BandcampRateLimitError,
)
from uyecat.infra.bandcamp.guard import (
    Resolver,
    check_public,
    resolve_host,
)
from uyecat.infra.bandcamp.trawl import (
    TrawlClient,
)
from uyecat.infra.http.client import (
    RETRIABLE_STATUS,
    RetryPolicy,
    Sleep,
)
from uyecat.infra.http.ratelimit import (
    AsyncTokenBucket,
)
from uyecat.settings import (
    BandcampSettings,
)

log = structlog.get_logger(__name__)

MAX_REDIRECTS = 5

_POLICY = RetryPolicy(max_retries=3, backoff_base=0.5, backoff_max=30.0)
_CHALLENGE_MARKERS = (
    "attention required! | cloudflare",
    "cf-chl-",
    "_fs-ch-",
)
# A release may be named like a challenge, so these count only as the whole page title.
_CHALLENGE_TITLES = frozenset({"just a moment...", "client challenge"})
_TITLE = re.compile(r"<title[^>]*>([^<]*)</title>")
_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
}
# Bandcamp bounces any client without a browser User-Agent between an account's own domain
# and *.bandcamp.com, so a plain httpx agent never reaches the page.
_BROWSER_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


def build_http_client(settings: BandcampSettings) -> httpx.AsyncClient:
    """Create the HTTP client owned by ``open_bandcamp`` for one run."""
    headers = dict(_HEADERS)
    headers["User-Agent"] = settings.user_agent.strip() or _BROWSER_USER_AGENT
    return httpx.AsyncClient(
        timeout=settings.timeout,
        headers=headers,
        cookies=build_cookies(settings),
        follow_redirects=False,
    )


def _retry_after(response: httpx.Response, now: datetime) -> float | None:
    raw = response.headers.get("Retry-After")
    if raw is None:
        return None
    text = raw.strip()
    if not text:
        return None
    try:
        return max(0.0, float(text))
    except ValueError:
        pass
    try:
        date_value = parsedate_to_datetime(text)
    except TypeError, ValueError, OverflowError:
        return None
    if date_value.tzinfo is None:
        date_value = date_value.replace(tzinfo=UTC)
    return max(0.0, (date_value - now).total_seconds())


class BandcampHttpClient:
    """Fetches text documents from Bandcamp with a rolling rate limit and retries."""

    def __init__(
        self,
        http: httpx.AsyncClient,
        settings: BandcampSettings,
        *,
        bucket: AsyncTokenBucket | None = None,
        sleep: Sleep = asyncio.sleep,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        trawl: TrawlClient | None = None,
        resolve: Resolver | None = None,
    ) -> None:
        self._resolve = resolve or resolve_host
        self._http = http
        self._settings = settings
        self._bucket = bucket or AsyncTokenBucket(settings.requests_per_second)
        self._sleep = sleep
        self._now = now
        self._trawl = trawl
        self._requests = 0

    @property
    def request_count(self) -> int:
        """Requests sent so far, retries and redirect hops included."""
        return self._requests

    async def get(self, url: str, *, endpoint: str = "") -> BandcampDocument:
        """Read *url* as a document: directly, or through TRAWL when Bandcamp refuses."""
        try:
            return self._unchallenged(await self._direct(url, endpoint), endpoint)
        except BandcampBlockedError:
            if self._trawl is None:
                raise
        log.warning(
            "bandcamp blocked; retrying through TRAWL",
            endpoint=endpoint or url,
            trawl_url=self._settings.trawl_url,
        )
        await self._bucket.acquire()
        self._requests += 1
        document = await self._trawl.scrape(url, endpoint=endpoint)
        # TRAWL follows redirects itself: what it reached is checked before it is believed.
        try:
            await self._check(document.url)
        except httpx.ConnectError as exc:
            raise BandcampHttpError(0, str(exc), endpoint) from exc
        return self._unchallenged(document, endpoint)

    async def _direct(self, url: str, endpoint: str) -> BandcampDocument:
        """Ask Bandcamp itself, retrying throttles and transient failures."""
        attempt = 0
        rate_waited = 0.0
        while True:
            last = attempt >= _POLICY.max_retries
            try:
                response = await self._send(url)
            except httpx.InvalidURL as exc:  # not an HTTPError, and no retry would help
                raise InvalidBandcampUrlError(f"not a usable URL: {url!r} ({exc})") from exc
            except httpx.HTTPError as exc:
                if last:
                    raise BandcampHttpError(
                        0, f"transport retries exhausted: {type(exc).__name__}", endpoint
                    ) from exc
                await self._back_off(attempt, endpoint or url, type(exc).__name__)
                attempt += 1
                continue

            if response.is_success:
                return self._document(response)
            if response.status_code == httpx.codes.TOO_MANY_REQUESTS:
                retry_after = _retry_after(response, self._now())
                # A wait under a second never uses up the time budget (`0`, a past date),
                # so like a missing header it counts as an attempt and backs off.
                if retry_after is None or retry_after < 1:
                    retry_after = _POLICY.delay(attempt)
                    if last:
                        raise self._rate_limit_error(retry_after, endpoint or url)
                    attempt += 1
                rate_waited = await self._wait_rate_limit(retry_after, rate_waited, endpoint or url)
                continue
            await self._handle_error(response, attempt, endpoint or url, last=last)
            attempt += 1

    async def _send(self, url: str) -> httpx.Response:
        """Send one request, following redirects by hand so each hop is paced and counted."""
        request = self._http.build_request("GET", url)
        seen = {request.url}
        for _ in range(MAX_REDIRECTS + 1):
            await self._check(str(request.url))
            await self._bucket.acquire()
            self._requests += 1
            response = await self._http.send(request, follow_redirects=False)
            following = response.next_request
            if following is None:
                return response
            if following.url in seen:
                break
            seen.add(following.url)
            request = following
        raise BandcampRedirectError(
            f"{url} redirects in a loop (accounts on their own domain do this)"
        )

    async def _check(self, url: str) -> None:
        try:
            await check_public(url, self._resolve)
        except OSError as exc:  # retried like any other failure to reach the host
            raise httpx.ConnectError(f"cannot resolve the host of {url!r}") from exc

    def _document(self, response: httpx.Response) -> BandcampDocument:
        content_type = response.headers.get("content-type", "")
        media_type = content_type.split(";", 1)[0].strip().lower()
        return BandcampDocument(
            url=str(response.url),
            body=response.text,
            content_type=media_type,
            fetched_at=self._now(),
        )

    async def _handle_error(
        self, response: httpx.Response, attempt: int, endpoint: str, *, last: bool
    ) -> None:
        status = response.status_code
        if status in NOT_FOUND_STATUS:
            raise BandcampNotFoundError(f"{status} {endpoint}")
        if status in BLOCKED_STATUS:
            raise BandcampBlockedError(f"Bandcamp refused access ({status}) for {endpoint}")
        if status in RETRIABLE_STATUS:
            if last:
                raise BandcampHttpError(status, response.reason_phrase, endpoint)
            await self._back_off(attempt, endpoint, str(status))
            return
        raise BandcampHttpError(status, response.reason_phrase, endpoint)

    async def _wait_rate_limit(self, retry_after: float, waited: float, endpoint: str) -> float:
        total = waited + retry_after
        if retry_after > self._settings.max_retry_after or total > self._settings.max_retry_after:
            raise self._rate_limit_error(retry_after, endpoint)
        log.warning("bandcamp rate limited", endpoint=endpoint, retry_after=retry_after)
        await self._sleep(retry_after)
        return total

    def _rate_limit_error(self, retry_after: float, endpoint: str) -> BandcampRateLimitError:
        resets_at = self._now() + timedelta(seconds=retry_after)
        return BandcampRateLimitError(
            f"Bandcamp rate limited until {resets_at:%H:%M UTC}; continue then, "
            f"committed work is kept",
            endpoint,
            resets_at,
        )

    @staticmethod
    def _unchallenged(document: BandcampDocument, endpoint: str) -> BandcampDocument:
        """Refuse a challenge: it comes with a success status, from TRAWL and Bandcamp alike."""
        head = document.body[:2000].lower()
        title = _TITLE.search(head)
        if any(marker in head for marker in _CHALLENGE_MARKERS) or (
            title is not None and " ".join(title[1].split()) in _CHALLENGE_TITLES
        ):
            raise BandcampBlockedError(
                f"Bandcamp presented a challenge for {endpoint or document.url}"
            )
        return document

    async def _back_off(self, attempt: int, endpoint: str, reason: str) -> None:
        delay = _POLICY.delay(attempt)
        log.warning(
            "bandcamp request retry",
            endpoint=endpoint,
            reason=reason,
            attempt=attempt,
        )
        await self._sleep(delay)
