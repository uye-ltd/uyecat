from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import structlog

from uyecat.infra.http.client import (
    QueryParams,
)
from uyecat.infra.spotify.client import (
    SpotifyHttpClient,
)
from uyecat.infra.spotify.errors import (
    SpotifyApiError,
)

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
    """Yield every item of a paged endpoint, walking until the pages run out."""
    async for _, item in iter_slots(client, path, page_size=page_size, params=params):
        if item is not None:
            yield item


async def iter_slots(
    client: SpotifyHttpClient,
    path: str,
    *,
    page_size: int,
    params: QueryParams | None = None,
) -> AsyncIterator[tuple[int, dict[str, Any] | None]]:
    """Like ``iter_items``, but with each entry's place in the listing, ``null`` ones too.

    The walk follows ``next``, so an empty or short page in the middle does not end it.
    """
    limit = page_size
    offset = 0
    followed: str | None = None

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

        # Places go by what was sent, nulls included.
        items = page.get("items") or []
        for place, item in enumerate(items, start=offset):
            yield place, item if isinstance(item, dict) else None

        link = page.get("next")
        if not link:
            return
        stated = _offset_in(link)
        following = offset + len(items) if stated is None else stated
        if following <= offset or link == followed:
            log.warning("offset stopped advancing, ending walk", path=path, offset=offset)
            return
        total = page.get("total")
        if not items and (not isinstance(total, int) or following >= total):
            return
        offset, followed = following, link


def _offset_in(link: str) -> int | None:
    """Read the offset a ``next`` link points at. The last one counts, if it names several."""
    try:
        return int(parse_qs(urlsplit(link).query)["offset"][-1])
    except KeyError, ValueError:
        return None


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

        items = page.get("items") or []
        for item in items:
            if isinstance(item, dict):
                yield item

        previous, after = after, (page.get("cursors") or {}).get("after")
        if not items or not after or not page.get("next"):
            return
        if after == previous:
            log.warning("cursor stopped advancing, ending walk", path=path, after=after)
            return
