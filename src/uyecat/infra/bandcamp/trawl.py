"""Optional fallback transport through a TRAWL scraping instance.

TRAWL is only used when a direct Bandcamp request is refused or challenged.  The
native ``/scrape`` endpoint returns the page HTML plus the final URL and target status,
so the rest of the Bandcamp client keeps its normal pacing, budget and error mapping.
"""

import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import httpx
import structlog

from uyecat.core.settings import BandcampSettings
from uyecat.domain.bandcamp import BandcampDocument
from uyecat.domain.errors import BandcampBlockedError, BandcampNotFoundError
from uyecat.infra.bandcamp.errors import BandcampHttpError

log = structlog.get_logger(__name__)

_BLOCKED_STATUS = frozenset({401, 403, 451})
_NOT_FOUND_STATUS = frozenset({404, 410})


def build_trawl_http_client(settings: BandcampSettings) -> httpx.AsyncClient:
    """Create the HTTP client used to talk to the configured TRAWL instance."""
    return httpx.AsyncClient(timeout=settings.trawl_timeout, follow_redirects=True)


class TrawlClient:
    """POSTs one URL to TRAWL's native ``/scrape`` endpoint."""

    def __init__(
        self,
        http: httpx.AsyncClient,
        settings: BandcampSettings,
        *,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._http = http
        self._settings = settings
        self._base_url = settings.trawl_url.strip().rstrip("/")
        self._now = now

    @property
    def endpoint(self) -> str:
        if self._base_url.endswith("/scrape"):
            return self._base_url
        return f"{self._base_url}/scrape"

    async def scrape(
        self,
        url: str,
        *,
        method: str = "GET",
        payload: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        endpoint: str = "",
    ) -> BandcampDocument:
        body: dict[str, Any] = {
            "url": url,
            "method": method,
            "maxTimeout": int(self._settings.trawl_timeout * 1000),
            "solveEmbeddedCaptchas": False,
        }
        if headers:
            body["headers"] = headers
        if payload is not None:
            body["body"] = _json_body(payload)
            body["headers"] = {**(headers or {}), "Content-Type": "application/json"}
        try:
            response = await self._http.post(self.endpoint, json=body)
        except httpx.HTTPError as exc:
            raise BandcampHttpError(
                0, f"TRAWL transport failed: {type(exc).__name__}", endpoint or url
            ) from exc
        if response.status_code != httpx.codes.OK:
            raise self._trawl_error(response, endpoint or url)
        return self._document(response, url, endpoint)

    def _document(
        self, response: httpx.Response, requested_url: str, endpoint: str
    ) -> BandcampDocument:
        try:
            data = response.json()
        except ValueError as exc:
            raise BandcampHttpError(
                response.status_code,
                "TRAWL returned a non-JSON response",
                endpoint or requested_url,
            ) from exc
        if not isinstance(data, dict) or not isinstance(data.get("html"), str):
            raise BandcampHttpError(
                response.status_code, "TRAWL returned no page HTML", endpoint or requested_url
            )
        status = _as_int(data.get("statusCode")) or httpx.codes.OK
        self._check_status(status, endpoint or requested_url)
        final_url = data.get("url")
        if not isinstance(final_url, str) or not final_url.strip():
            final_url = requested_url
        return BandcampDocument(
            url=final_url,
            body=str(data["html"]),
            content_type=_content_type(data),
            fetched_at=self._now(),
        )

    @staticmethod
    def _check_status(status: int, endpoint: str) -> None:
        if status in _NOT_FOUND_STATUS:
            raise BandcampNotFoundError(f"{status} {endpoint}")
        if status in _BLOCKED_STATUS:
            raise BandcampBlockedError(
                f"TRAWL could not clear Bandcamp access ({status}) for {endpoint}"
            )
        if status >= httpx.codes.BAD_REQUEST:
            raise BandcampHttpError(status, "TRAWL target returned an error", endpoint)

    def _trawl_error(self, response: httpx.Response, endpoint: str) -> BandcampHttpError:
        message = response.reason_phrase or "TRAWL request failed"
        try:
            data = response.json()
        except ValueError:
            data = None
        if isinstance(data, dict):
            detail = data.get("error") or data.get("message")
            if isinstance(detail, str) and detail.strip():
                message = detail.strip()
        return BandcampHttpError(response.status_code, message, endpoint)


def _json_body(payload: dict[str, Any]) -> str:
    return json.dumps(payload)


def _as_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return None


def _content_type(data: dict[str, Any]) -> str:
    raw = data.get("contentType")
    if not isinstance(raw, str) or not raw.strip():
        response_headers = data.get("responseHeaders")
        if isinstance(response_headers, dict):
            header = response_headers.get("content-type") or response_headers.get(
                "Content-Type"
            )
            raw = header if isinstance(header, str) else ""
    media = str(raw).split(";", 1)[0].strip().lower() if raw else ""
    return media or "text/html"
