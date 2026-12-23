"""HTTP transport for Bandcamp pages: pacing, retries and refusal mapping."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any

import httpx
import structlog

from uyecat.core.settings import BandcampSettings
from uyecat.domain.bandcamp import BandcampDocument
from uyecat.domain.errors import (
    BandcampBlockedError,
    BandcampNotFoundError,
    BandcampRedirectError,
    InvalidBandcampUrlError,
)
from uyecat.infra.bandcamp.errors import BandcampHttpError, BandcampRateLimitError
from uyecat.infra.bandcamp.trawl import TrawlClient
from uyecat.infra.http.client import RetryPolicy
from uyecat.infra.http.ratelimit import AsyncTokenBucket

log = structlog.get_logger(__name__)

Sleep = Callable[[float], Awaitable[None]]

MAX_REDIRECTS = 5

_POLICY = RetryPolicy(max_retries=3, backoff_base=0.5, backoff_max=30.0)
_RETRIABLE_STATUS = frozenset({429, *range(500, 600)})
_BLOCKED_STATUS = frozenset({401, 403, 451})
_NOT_FOUND_STATUS = frozenset({404, 410})
_CHALLENGE_MARKERS = (
    "just a moment...",
    "attention required! | cloudflare",
    "cf-chl-",
    "client challenge",
    "_fs-ch-",
)
_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
}
# Bandcamp bounces any client without a browser User-Agent between an account's own domain
# and *.bandcamp.com, so a plain httpx agent never reaches the page.
_BROWSER_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


def _cookie_pairs(value: str | dict[str, str]) -> dict[str, str]:
    """Normalise the configured cookies to a mapping for the client cookie jar."""
    if isinstance(value, dict):
        return {
            str(name).strip(): str(contents)
            for name, contents in value.items()
            if str(name).strip()
        }
    pairs: dict[str, str] = {}
    for part in value.split(";"):
        name, separator, contents = part.partition("=")
        if separator and name.strip():
            pairs[name.strip()] = contents.strip()
    return pairs


def build_http_client(settings: BandcampSettings) -> httpx.AsyncClient:
    """Create the HTTP client owned by ``open_bandcamp`` for one run."""
    headers = dict(_HEADERS)
    headers["User-Agent"] = settings.user_agent.strip() or _BROWSER_USER_AGENT
    cookies = _cookie_pairs(settings.cookies) or None
    return httpx.AsyncClient(
        timeout=settings.timeout,
        headers=headers,
        cookies=cookies,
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
    except (TypeError, ValueError, OverflowError):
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
    ) -> None:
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

    async def get(
        self,
        url: str,
        *,
        endpoint: str = "",
        headers: dict[str, str] | None = None,
    ) -> BandcampDocument:
        """Read *url* as a document, retrying throttles and transient failures."""
        return await self._request("GET", url, None, endpoint, headers)

    async def post_json(
        self, url: str, payload: dict[str, Any], *, endpoint: str = ""
    ) -> BandcampDocument:
        """POST a JSON body and read the response as a document."""
        return await self._request("POST", url, payload, endpoint, None)

    async def _request(
        self,
        method: str,
        url: str,
        payload: dict[str, Any] | None,
        endpoint: str,
        headers: dict[str, str] | None,
    ) -> BandcampDocument:
        attempt = 0
        rate_waited = 0.0
        while True:
            last = attempt >= _POLICY.max_retries
            try:
                response = await self._send(method, url, payload, headers)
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
                return await self._success_document(
                    response,
                    method=method,
                    url=url,
                    payload=payload,
                    headers=headers,
                    endpoint=endpoint,
                )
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
            fallen_back = await self._error_response(
                response,
                method=method,
                url=url,
                payload=payload,
                headers=headers,
                endpoint=endpoint,
                attempt=attempt,
                last=last,
            )
            if fallen_back is not None:
                return fallen_back
            attempt += 1

    async def _success_document(
        self,
        response: httpx.Response,
        *,
        method: str,
        url: str,
        payload: dict[str, Any] | None,
        headers: dict[str, str] | None,
        endpoint: str,
    ) -> BandcampDocument:
        try:
            return self._document(response, endpoint)
        except BandcampBlockedError as exc:
            return await self._fallback_or_raise(
                method=method,
                url=url,
                payload=payload,
                headers=headers,
                endpoint=endpoint,
                exc=exc,
            )

    async def _error_response(
        self,
        response: httpx.Response,
        *,
        method: str,
        url: str,
        payload: dict[str, Any] | None,
        headers: dict[str, str] | None,
        endpoint: str,
        attempt: int,
        last: bool,
    ) -> BandcampDocument | None:
        try:
            await self._handle_error(response, attempt, endpoint or url, last=last)
        except BandcampBlockedError as exc:
            return await self._fallback_or_raise(
                method=method,
                url=url,
                payload=payload,
                headers=headers,
                endpoint=endpoint,
                exc=exc,
            )
        return None

    async def _fallback_or_raise(
        self,
        *,
        method: str,
        url: str,
        payload: dict[str, Any] | None,
        headers: dict[str, str] | None,
        endpoint: str,
        exc: BandcampBlockedError,
    ) -> BandcampDocument:
        if self._trawl is None:
            raise exc
        return await self._trawl_fallback(method, url, payload, headers, endpoint)

    async def _trawl_fallback(
        self,
        method: str,
        url: str,
        payload: dict[str, Any] | None,
        headers: dict[str, str] | None,
        endpoint: str,
    ) -> BandcampDocument:
        if self._trawl is None:
            raise AssertionError("TRAWL fallback called without a client")
        log.warning(
            "bandcamp blocked; retrying through TRAWL",
            endpoint=endpoint or url,
            trawl_url=self._settings.trawl_url,
        )
        await self._bucket.acquire()
        self._requests += 1
        if method == "POST" and payload is not None:
            return await self._trawl.scrape(
                url, method=method, payload=payload, headers=headers, endpoint=endpoint
            )
        return await self._trawl.scrape(
            url, method=method, headers=headers, endpoint=endpoint
        )

    async def _send(
        self,
        method: str,
        url: str,
        payload: dict[str, Any] | None,
        headers: dict[str, str] | None,
    ) -> httpx.Response:
        """Send one request, following redirects by hand so each hop is paced and counted."""
        request = self._http.build_request(method, url, json=payload, headers=headers)
        seen = {request.url}
        for _ in range(MAX_REDIRECTS + 1):
            await self._bucket.acquire()
            self._requests += 1
            response = await self._http.send(request, follow_redirects=False)
            following = response.next_request
            if following is None:
                return response
            if following.url in seen:
                break
            seen.add(following.url)
            if headers:
                following.headers.update(headers)
            request = following
        raise BandcampRedirectError(
            f"{url} redirects in a loop (accounts on their own domain do this)"
        )

    def _document(self, response: httpx.Response, endpoint: str) -> BandcampDocument:
        self._check_challenge(response, endpoint)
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
        if status in _NOT_FOUND_STATUS:
            raise BandcampNotFoundError(f"{status} {endpoint}")
        if status in _BLOCKED_STATUS:
            raise BandcampBlockedError(f"Bandcamp refused access ({status}) for {endpoint}")
        if status in _RETRIABLE_STATUS:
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

    def _check_challenge(self, response: httpx.Response, endpoint: str) -> None:
        head = response.text[:2000].lower()
        if any(marker in head for marker in _CHALLENGE_MARKERS):
            raise BandcampBlockedError(
                f"Bandcamp presented a challenge for {endpoint or str(response.url)}"
            )

    async def _back_off(self, attempt: int, endpoint: str, reason: str) -> None:
        delay = _POLICY.delay(attempt)
        log.warning(
            "bandcamp request retry",
            endpoint=endpoint,
            reason=reason,
            attempt=attempt,
        )
        await self._sleep(delay)
