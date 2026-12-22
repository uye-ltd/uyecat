from collections.abc import AsyncIterator
from typing import Any

import httpx
import structlog

from uyecat.infra.http.client import QueryParams
from uyecat.infra.spotify.client import SpotifyHttpClient
from uyecat.infra.spotify.errors import SpotifyApiError

log = structlog.get_logger(__name__)

# The OpenAPI spec caps /artists/{id}/albums and /search at 10 items per page, while
# /albums/{id}/tracks still allows 50. Start from the configured size and step down once.
SAFE_PAGE_LIMIT = 10


async def iter_items(
    client: SpotifyHttpClient,
    path: str,
    *,
    page_size: int,
    params: QueryParams | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """Yield every item of a paged endpoint, walking offsets until the pages run out."""
    limit = page_size
    offset = 0

    while True:
        query = {**(params or {}), "limit": limit, "offset": offset}
        try:
            page = await client.get(path, query)
        except SpotifyApiError as exc:
            if exc.status_code != httpx.codes.BAD_REQUEST or limit <= SAFE_PAGE_LIMIT:
                raise
            log.warning("page size rejected, stepping down", path=path, limit=limit)
            limit = SAFE_PAGE_LIMIT
            continue

        items = [item for item in page.get("items") or [] if isinstance(item, dict)]
        for item in items:
            yield item

        if not items or not page.get("next"):
            return
        offset += len(items)


async def iter_cursor_items(
    client: SpotifyHttpClient,
    path: str,
    *,
    page_size: int,
    container: str,
    params: QueryParams | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """Walk a cursor-paged endpoint such as ``/me/following``.

    Offsets do not apply here: each page names the cursor for the next one under
    ``cursors.after``, and *container* is the key the page is nested under.
    """
    after: str | None = None

    while True:
        query = {**(params or {}), "limit": page_size}
        if after:
            query["after"] = after
        page = (await client.get(path, query)).get(container) or {}

        items = [item for item in page.get("items") or [] if isinstance(item, dict)]
        for item in items:
            yield item

        previous, after = after, (page.get("cursors") or {}).get("after")
        if not items or not after or not page.get("next"):
            return
        if after == previous:
            log.warning("cursor stopped advancing, ending walk", path=path, after=after)
            return
