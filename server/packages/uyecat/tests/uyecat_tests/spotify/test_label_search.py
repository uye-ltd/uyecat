"""Enumerating a label through search: paging, and the cap it stops at."""

from urllib.parse import parse_qs, urlparse

import httpx
import pytest
import respx

from uyecat.domain.models import (
    SearchPage,
)
from uyecat.infra.spotify.client import (
    SpotifyHttpClient,
)
from uyecat.infra.spotify.errors import (
    SpotifyUndocumentedError,
)
from uyecat.infra.spotify.gateway import (
    SEARCH_OFFSET_CAP,
    SpotifyCatalogGateway,
)
from uyecat_tests.spotify.conftest import (
    BASE_URL,
)


@pytest.fixture
def gateway(client: SpotifyHttpClient) -> SpotifyCatalogGateway:
    return SpotifyCatalogGateway(client, allow_undocumented=True)


def album_page(ids: list[str], *, total: int = 10, has_next: bool = False) -> dict[str, object]:
    """Build a page shaped like Spotify's, with the two fields that lie about the end."""
    return {
        "albums": {
            "total": total,
            "next": "…" if has_next else None,
            "items": [
                {"id": album_id, "name": album_id, "album_type": "album"} for album_id in ids
            ],
        }
    }


def queries() -> list[str]:
    """Collect the `q` of every search made, in order."""
    return [
        parse_qs(urlparse(str(call.request.url)).query)["q"][0]
        for call in respx.calls
        if "/search" in str(call.request.url)
    ]


def offsets() -> list[str]:
    return [
        parse_qs(urlparse(str(call.request.url)).query)["offset"][0]
        for call in respx.calls
        if "/search" in str(call.request.url)
    ]


async def collect(gateway: SpotifyCatalogGateway, label: str = "Warp") -> list[SearchPage]:
    return [page async for page in gateway.iter_label_albums(label)]


# --- the gate ---------------------------------------------------------------


async def test_the_undocumented_filter_is_refused_by_default(
    client: SpotifyHttpClient,
) -> None:
    closed = SpotifyCatalogGateway(client)

    with pytest.raises(SpotifyUndocumentedError, match="ALLOW_UNDOCUMENTED"):
        await collect(closed)


# --- query and paging -------------------------------------------------------


@respx.mock
async def test_the_label_filter_is_quoted_into_the_query(
    gateway: SpotifyCatalogGateway,
) -> None:
    respx.get(f"{BASE_URL}/search").mock(
        side_effect=[
            httpx.Response(200, json=album_page(["a"])),
            httpx.Response(200, json=album_page([])),
        ]
    )

    await collect(gateway, "Warp Records")

    assert queries()[0] == 'label:"Warp Records"'


@respx.mock
async def test_paging_runs_until_an_empty_page(gateway: SpotifyCatalogGateway) -> None:
    """Spotify's `total` is a lower bound that grows as you page, so it cannot end the walk."""
    respx.get(f"{BASE_URL}/search").mock(
        side_effect=[
            httpx.Response(200, json=album_page(["a", "b"], total=2, has_next=False)),
            httpx.Response(200, json=album_page(["c"], total=30)),
            httpx.Response(200, json=album_page([], total=3)),
        ]
    )

    pages = await collect(gateway)

    assert [s.value for page in pages for s in page.source_ids] == ["a", "b", "c"]
    assert offsets() == ["0", "2", "3"]


@respx.mock
async def test_an_empty_first_page_yields_nothing(gateway: SpotifyCatalogGateway) -> None:
    respx.get(f"{BASE_URL}/search").mock(
        return_value=httpx.Response(200, json=album_page([], total=0))
    )

    assert await collect(gateway) == []


@respx.mock
async def test_a_hit_without_an_id_is_dropped(gateway: SpotifyCatalogGateway) -> None:
    respx.get(f"{BASE_URL}/search").mock(
        side_effect=[
            httpx.Response(
                200, json={"albums": {"total": 2, "items": [{"id": "a"}, {"name": "withdrawn"}]}}
            ),
            httpx.Response(200, json=album_page([])),
        ]
    )

    pages = await collect(gateway)

    assert [s.value for s in pages[0].source_ids] == ["a"]


@respx.mock
async def test_a_year_span_narrows_the_query(gateway: SpotifyCatalogGateway) -> None:
    respx.get(f"{BASE_URL}/search").mock(
        side_effect=[
            httpx.Response(200, json=album_page(["a"])),
            httpx.Response(200, json=album_page([])),
        ]
    )

    [page async for page in gateway.iter_label_albums("Warp", years=(1990, 1999))]

    assert queries()[0] == 'label:"Warp" year:1990-1999'


# --- the cap ----------------------------------------------------------------


@respx.mock
async def test_the_walk_stops_at_the_offset_cap_and_admits_it(
    gateway: SpotifyCatalogGateway,
) -> None:
    """Search refuses an offset past 1000, so the rest is unreachable and must be flagged."""
    ids = [f"id-{i}" for i in range(SEARCH_OFFSET_CAP)]
    respx.get(f"{BASE_URL}/search").mock(
        return_value=httpx.Response(200, json=album_page(ids, total=SEARCH_OFFSET_CAP + 500))
    )

    pages = await collect(gateway)

    assert len(queries()) == 1
    assert sum(len(page.source_ids) for page in pages) == SEARCH_OFFSET_CAP
    assert pages[-1].truncated


@respx.mock
async def test_a_result_set_inside_the_cap_is_not_flagged(
    gateway: SpotifyCatalogGateway,
) -> None:
    respx.get(f"{BASE_URL}/search").mock(
        side_effect=[
            httpx.Response(200, json=album_page(["a"], total=SEARCH_OFFSET_CAP + 500)),
            httpx.Response(200, json=album_page([])),
        ]
    )

    pages = await collect(gateway)

    assert not any(page.truncated for page in pages)


@respx.mock
async def test_null_hits_still_count_towards_the_offset(gateway: SpotifyCatalogGateway) -> None:
    def hits(*items: object) -> httpx.Response:
        return httpx.Response(200, json={"albums": {"items": list(items)}})

    respx.get(f"{BASE_URL}/search").mock(
        side_effect=[hits({"id": "a"}, None), hits(None, None), hits({"id": "b"}), hits()]
    )

    pages = await collect(gateway)

    assert [s.value for page in pages for s in page.source_ids] == ["a", "b"]
    assert offsets() == ["0", "2", "4", "5"]
