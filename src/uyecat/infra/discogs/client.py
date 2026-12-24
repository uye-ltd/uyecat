import asyncio
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from uyecat.core.settings import DiscogsSettings
from uyecat.infra.discogs.errors import (
    DiscogsApiError,
    DiscogsAuthRejectedError,
    DiscogsNotFoundError,
    DiscogsRateLimitError,
)
from uyecat.infra.http.client import (
    QueryParams,
    RetryingHttpClient,
    RetryPolicy,
    Sleep,
    error_message,
)
from uyecat.infra.http.ratelimit import AsyncTokenBucket

# Discogs counts requests over a moving minute, so that is how long a 429 without a
# Retry-After is worth waiting.
RATE_WINDOW = 60.0


class DiscogsHttpClient(RetryingHttpClient):
    """Single entry point for Discogs reads: auth, pacing, retries and error mapping.

    The token is only ever placed in the request header; it is never logged or put in an error.
    """

    def __init__(
        self,
        http: httpx.AsyncClient,
        settings: DiscogsSettings,
        *,
        bucket: AsyncTokenBucket | None = None,
        sleep: Sleep = asyncio.sleep,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        super().__init__(
            http,
            source="discogs",
            policy=RetryPolicy(settings.max_retries, settings.backoff_base, settings.backoff_max),
            max_retry_after=settings.max_retry_after,
            bucket=bucket or AsyncTokenBucket(settings.rate_per_minute / RATE_WINDOW, 1.0),
            sleep=sleep,
            now=now,
        )
        self._settings = settings

    @property
    def has_token(self) -> bool:
        return self._settings.has_token

    async def get(self, path: str, params: QueryParams | None = None) -> dict[str, Any]:
        """GET a resource, retrying throttled and transient failures."""
        return await self._get_json(f"{self._settings.base_url.rstrip('/')}{path}", params, path)

    async def _headers(self) -> dict[str, str]:
        if not self._settings.has_token:
            return {}
        token = self._settings.token.get_secret_value().strip()
        return {"Authorization": f"Discogs token={token}"}

    def _decode(self, response: httpx.Response, path: str) -> dict[str, Any]:
        """Drop NUL characters: people paste them into Discogs, and PostgreSQL stores none."""
        payload: dict[str, Any] = _without_nul(super()._decode(response, path))
        return payload

    def _wait_without_header(self) -> float:
        return min(RATE_WINDOW, self._policy.backoff_max)

    def _error(self, status: int, message: str, path: str) -> DiscogsApiError:
        if status == httpx.codes.NOT_FOUND:
            return DiscogsNotFoundError(status, message, path)
        if status in (httpx.codes.UNAUTHORIZED, httpx.codes.FORBIDDEN):
            return DiscogsAuthRejectedError(status, message, path)
        return DiscogsApiError(status, message, path)

    def _rate_limited(
        self, response: httpx.Response, path: str, retry_after: float
    ) -> DiscogsRateLimitError:
        resets_at = self._now() + timedelta(seconds=retry_after)
        return DiscogsRateLimitError(
            httpx.codes.TOO_MANY_REQUESTS,
            f"rate limited until {resets_at:%H:%M UTC}; go on then, committed work is kept. "
            f"Raise UYECAT_DISCOGS_MAX_RETRY_AFTER to wait longer instead "
            f"({error_message(response)})",
            path,
            resets_at,
        )


def _without_nul(value: Any) -> Any:  # noqa: ANN401 - any JSON value
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, list):
        return [_without_nul(item) for item in value]
    if isinstance(value, dict):
        return {_without_nul(key): _without_nul(item) for key, item in value.items()}
    return value


def build_http_client(settings: DiscogsSettings) -> httpx.AsyncClient:
    """Create the shared httpx client; the caller owns its lifetime.

    Without a configured ``user_agent`` httpx's own is kept: Discogs has refused agents that
    name a tool.
    """
    headers = {"Accept": "application/vnd.discogs.v2.discogs+json"}
    if settings.user_agent.strip():
        headers["User-Agent"] = settings.user_agent.strip()
    return httpx.AsyncClient(timeout=settings.timeout, headers=headers)
