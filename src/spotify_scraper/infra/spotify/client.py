import asyncio
import random
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

import httpx
import structlog

from spotify_scraper.core.settings import ApiSettings
from spotify_scraper.infra.spotify.errors import (
    SpotifyApiError,
    SpotifyEndpointRetiredError,
    SpotifyNotFoundError,
    SpotifyRateLimitError,
)
from spotify_scraper.infra.spotify.ratelimit import AsyncTokenBucket

log = structlog.get_logger(__name__)

QueryParams = Mapping[str, str | int | float | bool | None]

_RETRIABLE_STATUS = frozenset({httpx.codes.TOO_MANY_REQUESTS, *range(500, 600)})
_RETIRED_STATUS = frozenset({httpx.codes.FORBIDDEN, httpx.codes.GONE})


class TokenProvider(Protocol):
    async def token(self, *, force_refresh: bool = False) -> str: ...


class SpotifyHttpClient:
    """Single entry point for Web API reads: auth, pacing, retries and error mapping."""

    def __init__(
        self,
        http: httpx.AsyncClient,
        tokens: TokenProvider,
        settings: ApiSettings,
        *,
        bucket: AsyncTokenBucket | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._http = http
        self._tokens = tokens
        self._settings = settings
        self._bucket = bucket or AsyncTokenBucket(settings.requests_per_second)
        self._semaphore = asyncio.Semaphore(settings.concurrency)
        self._sleep = sleep
        self._now = now
        self._requests = 0

    @property
    def request_count(self) -> int:
        """Requests sent so far, retries included. What a run budget is measured against."""
        return self._requests

    async def get(self, path: str, params: QueryParams | None = None) -> dict[str, Any]:
        """GET a catalog resource, retrying throttled and transient failures."""
        url = path if path.startswith("http") else f"{self._settings.base_url}{path}"
        query = {k: v for k, v in (params or {}).items() if v is not None}
        refreshed = False

        for attempt in range(self._settings.max_retries + 1):
            try:
                response = await self._send(url, query)
            except httpx.HTTPError as exc:
                if attempt == self._settings.max_retries:
                    raise SpotifyApiError(
                        0, f"transport retries exhausted: {type(exc).__name__}", path
                    ) from exc
                await self._backoff(attempt, path, reason=type(exc).__name__)
                continue

            if response.is_success:
                return self._decode(response, path)

            status = response.status_code
            if (
                status == httpx.codes.UNAUTHORIZED
                and not refreshed
                and attempt < self._settings.max_retries
            ):
                refreshed = True
                await self._tokens.token(force_refresh=True)
                continue
            if status in _RETRIABLE_STATUS:
                if attempt == self._settings.max_retries:
                    if status == httpx.codes.TOO_MANY_REQUESTS:
                        retry_after = _parse_retry_after(response)
                        raise SpotifyRateLimitError(
                            status,
                            _error_message(response),
                            path,
                            self._now() + timedelta(seconds=retry_after or 0),
                        )
                    raise self._map_error(response, path)
                await self._wait_before_retry(response, attempt, path)
                continue

            raise self._map_error(response, path)

        raise AssertionError("retry loop must return or raise")

    async def _send(self, url: str, query: QueryParams) -> httpx.Response:
        token = await self._tokens.token()
        await self._bucket.acquire()
        self._requests += 1
        async with self._semaphore:
            return await self._http.get(
                url,
                params=dict(query),
                headers={"Authorization": f"Bearer {token}"},
            )

    async def _wait_before_retry(self, response: httpx.Response, attempt: int, path: str) -> None:
        if response.status_code == httpx.codes.TOO_MANY_REQUESTS:
            retry_after = _parse_retry_after(response)
            if retry_after is not None:
                self._refuse_long_wait(retry_after, path)
                log.warning("spotify rate limited", path=path, retry_after=retry_after)
                await self._sleep(retry_after)
                return
        await self._backoff(attempt, path, reason=str(response.status_code))

    def _refuse_long_wait(self, retry_after: float, path: str) -> None:
        """Stop rather than sleep off an exhausted quota.

        A Retry-After measured in hours means the app's quota is spent; sleeping through it
        would look like a hung process and hold the run open for a day.
        """
        if retry_after <= self._settings.max_retry_after:
            return
        resets_at = self._now() + timedelta(seconds=retry_after)
        raise SpotifyRateLimitError(
            httpx.codes.TOO_MANY_REQUESTS,
            # The moment, not the duration: an operator has to decide when to come back,
            # and "22.6h" makes them do the arithmetic that the header already answered.
            f"rate limited until {resets_at:%H:%M UTC} (in {_humanize(retry_after)}); the "
            f"app's quota looks exhausted. Re-run then — committed work is kept. Raise "
            f"SPOTIFY_SCRAPER_MAX_RETRY_AFTER above {retry_after:.0f} to wait it out instead",
            path,
            resets_at,
        )

    async def _backoff(self, attempt: int, path: str, *, reason: str) -> None:
        base = self._settings.backoff_base
        delay = min(self._settings.backoff_max, base * 2**attempt)
        jitter = random.uniform(0, base)  # noqa: S311 - jitter, not a security decision
        log.warning("spotify request retry", path=path, reason=reason, attempt=attempt)
        await self._sleep(delay + jitter)

    def _decode(self, response: httpx.Response, path: str) -> dict[str, Any]:
        try:
            payload = response.json()
        except ValueError as exc:
            raise SpotifyApiError(response.status_code, "malformed JSON body", path) from exc
        if not isinstance(payload, dict):
            raise SpotifyApiError(response.status_code, "expected a JSON object", path)
        return payload

    def _map_error(self, response: httpx.Response, path: str) -> SpotifyApiError:
        status = response.status_code
        message = _error_message(response)
        if status == httpx.codes.NOT_FOUND:
            return SpotifyNotFoundError(status, message, path)
        if status in _RETIRED_STATUS:
            return SpotifyEndpointRetiredError(status, message, path)
        return SpotifyApiError(status, message, path)


def _humanize(seconds: float) -> str:
    if seconds < 60:  # noqa: PLR2004 - reading as seconds below a minute
        return f"{seconds:.0f}s"
    if seconds < 3600:  # noqa: PLR2004 - reading as minutes below an hour
        return f"{seconds / 60:.0f}m"
    return f"{seconds / 3600:.1f}h"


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
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict) and error.get("message"):
            return str(error["message"])
        if isinstance(error, str):
            return error
    return response.reason_phrase


def build_http_client(settings: ApiSettings) -> httpx.AsyncClient:
    """Create the shared httpx client; the caller owns its lifetime."""
    return httpx.AsyncClient(
        timeout=settings.timeout,
        limits=httpx.Limits(max_connections=settings.concurrency * 2),
        headers={"Accept": "application/json"},
    )
