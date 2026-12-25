import asyncio
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

import httpx

from uyecat.infra.http.client import (
    QueryParams,
    RetryingHttpClient,
    RetryPolicy,
    Sleep,
    error_message,
)
from uyecat.infra.http.ratelimit import (
    AsyncTokenBucket,
)
from uyecat.infra.spotify.errors import (
    SpotifyApiError,
    SpotifyEndpointRetiredError,
    SpotifyNotFoundError,
    SpotifyRateLimitError,
)
from uyecat.settings import (
    ApiSettings,
)

_RETIRED_STATUS = frozenset({httpx.codes.FORBIDDEN, httpx.codes.GONE})


class TokenProvider(Protocol):
    async def token(self, *, refused: str | None = None) -> str:
        """Return a usable token. *refused* is one the API answered 401 to.

        It is renewed only if it is still the current one, so many requests refused together
        cost one renewal.
        """
        ...


def retry_policy(settings: ApiSettings) -> RetryPolicy:
    return RetryPolicy(settings.max_retries, settings.backoff_base, settings.backoff_max)


class SpotifyHttpClient(RetryingHttpClient):
    """Single entry point for Web API reads: auth, pacing, retries and error mapping."""

    def __init__(
        self,
        http: httpx.AsyncClient,
        tokens: TokenProvider,
        settings: ApiSettings,
        *,
        bucket: AsyncTokenBucket | None = None,
        sleep: Sleep = asyncio.sleep,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        super().__init__(
            http,
            source="spotify",
            policy=retry_policy(settings),
            max_retry_after=settings.max_retry_after,
            bucket=bucket or AsyncTokenBucket(settings.requests_per_second),
            concurrency=settings.concurrency,
            sleep=sleep,
            now=now,
        )
        self._tokens = tokens
        self._base_url = settings.base_url

    async def get(self, path: str, params: QueryParams | None = None) -> dict[str, Any]:
        """GET a catalog resource, retrying throttled and transient failures."""
        url = path if path.startswith("http") else f"{self._base_url}{path}"
        return await self._get_json(url, params, path)

    async def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {await self._tokens.token()}"}

    async def _renew_authorization(self, refused: httpx.Response) -> bool:
        sent = refused.request.headers["Authorization"].removeprefix("Bearer ")
        await self._tokens.token(refused=sent)
        return True

    def _error(self, status: int, message: str, path: str) -> SpotifyApiError:
        if status == httpx.codes.NOT_FOUND:
            return SpotifyNotFoundError(status, message, path)
        if status in _RETIRED_STATUS:
            return SpotifyEndpointRetiredError(status, message, path)
        return SpotifyApiError(status, message, path)

    def _rate_limited(
        self, response: httpx.Response, path: str, retry_after: float
    ) -> SpotifyRateLimitError:
        """Report an exhausted quota rather than sleep it off.

        A Retry-After measured in hours means the app's quota is spent; sleeping through it
        would look like a hung process and hold the run open for a day.
        """
        resets_at = self._now() + timedelta(seconds=retry_after)
        message = error_message(response)
        if retry_after > self._max_retry_after:
            # The moment, not the duration: an operator has to decide when to come back,
            # and "22.6h" makes them do the arithmetic that the header already answered.
            message = (
                f"rate limited until {resets_at:%H:%M UTC} (in {_humanize(retry_after)}); the "
                f"app's quota looks exhausted. Re-run then — committed work is kept. Raise "
                f"UYECAT_MAX_RETRY_AFTER above {retry_after:.0f} to wait it out instead"
            )
        return SpotifyRateLimitError(httpx.codes.TOO_MANY_REQUESTS, message, path, resets_at)


def _humanize(seconds: float) -> str:
    if seconds < 60:  # noqa: PLR2004 - reading as seconds below a minute
        return f"{seconds:.0f}s"
    if seconds < 3600:  # noqa: PLR2004 - reading as minutes below an hour
        return f"{seconds / 60:.0f}m"
    return f"{seconds / 3600:.1f}h"


def build_http_client(settings: ApiSettings) -> httpx.AsyncClient:
    """Create the shared httpx client; the caller owns its lifetime."""
    return httpx.AsyncClient(
        timeout=settings.timeout,
        limits=httpx.Limits(max_connections=settings.concurrency * 2),
        headers={"Accept": "application/json"},
    )
