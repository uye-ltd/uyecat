"""What every JSON API client does the same way: pacing, retries, waiting out a 429."""

import asyncio
import random
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager, nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
import structlog

from uyecat.infra.http.ratelimit import (
    AsyncTokenBucket,
)

log = structlog.get_logger(__name__)

QueryParams = Mapping[str, str | int | float | bool | None]
Sleep = Callable[[float], Awaitable[None]]

RETRIABLE_STATUS = frozenset({httpx.codes.TOO_MANY_REQUESTS, *range(500, 600)})


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    max_retries: int
    backoff_base: float
    backoff_max: float

    def delay(self, attempt: int) -> float:
        jitter = random.uniform(0, self.backoff_base)  # noqa: S311 - not a security decision
        return min(self.backoff_max, self.backoff_base * 2**attempt) + jitter


class RetryingHttpClient(ABC):
    """Reads JSON objects. A subclass adds authorization, its errors and its view of a 429.

    Satisfies ``RequestMeter``, so a run budget can be checked between units of work.
    """

    def __init__(
        self,
        http: httpx.AsyncClient,
        *,
        source: str,
        policy: RetryPolicy,
        max_retry_after: float,
        bucket: AsyncTokenBucket,
        concurrency: int | None = None,
        sleep: Sleep = asyncio.sleep,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._http = http
        self._source = source
        self._policy = policy
        self._max_retry_after = max_retry_after
        self._bucket = bucket
        self._slots: AbstractAsyncContextManager[None] = (
            asyncio.Semaphore(concurrency) if concurrency else nullcontext()
        )
        self._sleep = sleep
        self._now = now
        self._requests = 0
        self._pauses = 0
        self._resumed = asyncio.Event()
        self._resumed.set()

    @property
    def request_count(self) -> int:
        """Requests sent so far, retries included. What a run budget is measured against."""
        return self._requests

    @abstractmethod
    async def _headers(self) -> dict[str, str]:
        """Return the headers that authorize one request."""

    @abstractmethod
    def _error(self, status: int, message: str, path: str) -> Exception:
        """Build the error of this source for a failed request. Status 0 is no answer at all."""

    @abstractmethod
    def _rate_limited(self, response: httpx.Response, path: str, retry_after: float) -> Exception:
        """Build the error for a 429 this run will not wait out."""

    async def _renew_authorization(self, refused: httpx.Response) -> bool:  # noqa: ARG002
        """Answer the 401 *refused*. True when the request is worth sending once more."""
        return False

    def _wait_without_header(self) -> float | None:
        """How long to wait on a 429 with no Retry-After; ``None`` to back off as on a 5xx."""
        return None

    async def _get_json(self, url: str, params: QueryParams | None, path: str) -> dict[str, Any]:
        """GET *url*, retrying throttled and transient failures. Errors name *path*."""
        query = {k: v for k, v in (params or {}).items() if v is not None}
        renewed = False
        attempt = 0
        while True:
            last = attempt == self._policy.max_retries
            try:
                response = await self._send(url, query)
            except httpx.HTTPError as exc:
                reason = type(exc).__name__
                if last:
                    raise self._error(0, f"transport retries exhausted: {reason}", path) from exc
                await self._back_off(attempt, path, reason)
                attempt += 1
                continue
            if response.is_success:
                return self._decode(response, path)
            status = response.status_code
            if status == httpx.codes.UNAUTHORIZED and not renewed and not last:
                renewed = True
                if await self._renew_authorization(response):
                    attempt += 1
                    continue
            if status not in RETRIABLE_STATUS:
                raise self._error(status, error_message(response), path)
            await self._wait_before_retry(response, attempt, path, last=last)
            attempt += 1

    async def _send(self, url: str, query: dict[str, Any]) -> httpx.Response:
        await self._bucket.acquire()
        async with self._slots:
            await self._resumed.wait()
            # Read last: a token can be replaced while this request waits for its turn.
            headers = await self._headers()
            self._requests += 1
            return await self._http.get(url, params=query, headers=headers)

    async def _wait_before_retry(
        self, response: httpx.Response, attempt: int, path: str, *, last: bool
    ) -> None:
        """Wait as the response asks, or raise when it is not worth waiting any more."""
        status = response.status_code
        if status != httpx.codes.TOO_MANY_REQUESTS:
            if last:
                raise self._error(status, error_message(response), path)
            await self._back_off(attempt, path, str(status))
            return
        stated = parse_retry_after(response)
        retry_after = self._wait_without_header() if stated is None else stated
        if last or (retry_after or 0) > self._max_retry_after:
            raise self._rate_limited(response, path, retry_after or 0)
        if retry_after is None:
            await self._back_off(attempt, path, str(status))
            return
        log.warning("rate limited", source=self._source, path=path, retry_after=retry_after)
        await self._pause(retry_after)

    async def _pause(self, seconds: float) -> None:
        """Wait, and hold back every other request too: the 429 was about all of them."""
        self._pauses += 1
        self._resumed.clear()
        try:
            await self._sleep(seconds)
        finally:
            self._pauses -= 1
            if not self._pauses:
                self._resumed.set()

    async def _back_off(self, attempt: int, path: str, reason: str) -> None:
        log.warning("request retry", source=self._source, path=path, reason=reason, attempt=attempt)
        await self._sleep(self._policy.delay(attempt))

    def _decode(self, response: httpx.Response, path: str) -> dict[str, Any]:
        try:
            payload = response.json()
        except ValueError as exc:
            raise self._error(response.status_code, "malformed JSON body", path) from exc
        if not isinstance(payload, dict):
            raise self._error(response.status_code, "expected a JSON object", path)
        return payload


def parse_retry_after(response: httpx.Response) -> float | None:
    raw = response.headers.get("Retry-After")
    if raw is None:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        return None


def error_message(response: httpx.Response) -> str:
    """Find the reason in ``{"error": {"message"}}``, ``{"error"}`` or ``{"message"}``."""
    try:
        body = response.json()
    except ValueError:
        return response.text[:200] or response.reason_phrase
    if isinstance(body, dict):
        error = body.get("error")
        found = error.get("message") if isinstance(error, dict) else error or body.get("message")
        # OAuth puts the reason beside a short code.
        if found and (description := body.get("error_description")):
            found = f"{found}: {description}"
        if found:
            return str(found)
    return response.reason_phrase
