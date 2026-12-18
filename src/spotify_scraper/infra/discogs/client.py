import asyncio
import random
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import structlog

from spotify_scraper.core.settings import DiscogsSettings
from spotify_scraper.infra.discogs.errors import (
    DiscogsApiError,
    DiscogsAuthRejectedError,
    DiscogsNotFoundError,
    DiscogsRateLimitError,
)
from spotify_scraper.infra.http.ratelimit import AsyncTokenBucket

log = structlog.get_logger(__name__)

QueryParams = Mapping[str, str | int | float | bool | None]

# Discogs counts requests over a moving minute, so that is how long a 429 without a
# Retry-After is worth waiting.
RATE_WINDOW = 60.0

_RETRIABLE_STATUS = frozenset({httpx.codes.TOO_MANY_REQUESTS, *range(500, 600)})


class DiscogsHttpClient:
    """Single entry point for Discogs reads: auth, pacing, retries and error mapping.

    Satisfies ``RequestMeter`` so a run budget can be checked between units of work. The
    token is only ever placed in the request header; it is never logged or put in an error.
    """

    def __init__(
        self,
        http: httpx.AsyncClient,
        settings: DiscogsSettings,
        *,
        bucket: AsyncTokenBucket | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._http = http
        self._settings = settings
        self._bucket = bucket or AsyncTokenBucket(settings.rate_per_minute / RATE_WINDOW, 1.0)
        self._sleep = sleep
        self._now = now
        self._requests = 0

    @property
    def request_count(self) -> int:
        """Requests sent so far, retries included. What a run budget is measured against."""
        return self._requests

    @property
    def has_token(self) -> bool:
        return self._settings.has_token

    async def get(self, path: str, params: QueryParams | None = None) -> dict[str, Any]:
        """GET a resource, retrying throttled and transient failures."""
        url = f"{self._settings.base_url.rstrip('/')}{path}"
        query = {k: v for k, v in (params or {}).items() if v is not None}

        for attempt in range(self._settings.max_retries + 1):
            try:
                response = await self._send(url, query)
            except httpx.HTTPError as exc:
                if attempt == self._settings.max_retries:
                    raise DiscogsApiError(
                        0, f"transport retries exhausted: {type(exc).__name__}", path
                    ) from exc
                await self._backoff(attempt, path, reason=type(exc).__name__)
                continue

            if response.is_success:
                return self._decode(response, path)

            status = response.status_code
            if status in _RETRIABLE_STATUS:
                if attempt == self._settings.max_retries:
                    if status == httpx.codes.TOO_MANY_REQUESTS:
                        raise self._rate_limited(response, path, _parse_retry_after(response))
                    raise self._map_error(response, path)
                await self._wait_before_retry(response, attempt, path)
                continue
            raise self._map_error(response, path)

        raise AssertionError("retry loop must return or raise")

    async def _send(self, url: str, query: QueryParams) -> httpx.Response:
        await self._bucket.acquire()
        self._requests += 1
        headers = {}
        if self._settings.has_token:
            token = self._settings.token.get_secret_value().strip()
            headers["Authorization"] = f"Discogs token={token}"
        return await self._http.get(url, params=dict(query), headers=headers)

    async def _wait_before_retry(self, response: httpx.Response, attempt: int, path: str) -> None:
        if response.status_code == httpx.codes.TOO_MANY_REQUESTS:
            retry_after = _parse_retry_after(response)
            if retry_after is None:
                retry_after = min(RATE_WINDOW, self._settings.backoff_max)
            if retry_after > self._settings.max_retry_after:
                raise self._rate_limited(response, path, retry_after)
            log.warning("discogs rate limited", path=path, retry_after=retry_after)
            await self._sleep(retry_after)
            return
        await self._backoff(attempt, path, reason=str(response.status_code))

    def _rate_limited(
        self, response: httpx.Response, path: str, retry_after: float | None
    ) -> DiscogsRateLimitError:
        resets_at = self._now() + timedelta(seconds=retry_after or 0)
        return DiscogsRateLimitError(
            httpx.codes.TOO_MANY_REQUESTS,
            f"rate limited until {resets_at:%H:%M UTC}; re-run then, committed work is kept. "
            f"Raise SPOTIFY_SCRAPER_DISCOGS_MAX_RETRY_AFTER to wait longer instead "
            f"({_error_message(response)})",
            path,
            resets_at,
        )

    async def _backoff(self, attempt: int, path: str, *, reason: str) -> None:
        base = self._settings.backoff_base
        delay = min(self._settings.backoff_max, base * 2**attempt)
        jitter = random.uniform(0, base)  # noqa: S311 - jitter, not a security decision
        log.warning("discogs request retry", path=path, reason=reason, attempt=attempt)
        await self._sleep(delay + jitter)

    def _decode(self, response: httpx.Response, path: str) -> dict[str, Any]:
        try:
            payload = response.json()
        except ValueError as exc:
            raise DiscogsApiError(response.status_code, "malformed JSON body", path) from exc
        if not isinstance(payload, dict):
            raise DiscogsApiError(response.status_code, "expected a JSON object", path)
        return payload

    def _map_error(self, response: httpx.Response, path: str) -> DiscogsApiError:
        status = response.status_code
        message = _error_message(response)
        if status == httpx.codes.NOT_FOUND:
            return DiscogsNotFoundError(status, message, path)
        if status in (httpx.codes.UNAUTHORIZED, httpx.codes.FORBIDDEN):
            return DiscogsAuthRejectedError(status, message, path)
        return DiscogsApiError(status, message, path)


def _parse_retry_after(response: httpx.Response) -> float | None:
    raw = response.headers.get("Retry-After")
    if raw is None:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        return None


def _error_message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text[:200] or response.reason_phrase
    if isinstance(body, dict) and body.get("message"):
        return str(body["message"])
    return response.reason_phrase


def build_http_client(settings: DiscogsSettings) -> httpx.AsyncClient:
    """Create the shared httpx client; the caller owns its lifetime.

    Without a configured ``user_agent`` httpx's own is kept: Discogs has refused agents that
    name a tool.
    """
    headers = {"Accept": "application/vnd.discogs.v2.discogs+json"}
    if settings.user_agent.strip():
        headers["User-Agent"] = settings.user_agent.strip()
    return httpx.AsyncClient(timeout=settings.timeout, headers=headers)
