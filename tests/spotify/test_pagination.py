from typing import Any

import httpx
import pytest
import respx

from spotify_scraper.infrastructure.spotify.client import SpotifyHttpClient
from spotify_scraper.infrastructure.spotify.errors import SpotifyApiError
from spotify_scraper.infrastructure.spotify.pagination import SAFE_PAGE_LIMIT, iter_items
from tests.spotify.conftest import BASE_URL

PATH = "/artists/abc/albums"
URL = f"{BASE_URL}{PATH}"


def page(items: list[dict[str, Any]], *, has_next: bool) -> httpx.Response:
    return httpx.Response(
        200,
        json={"items": items, "next": "https://api.spotify.com/v1/next" if has_next else None},
    )


@respx.mock
async def test_all_pages_are_walked(client: SpotifyHttpClient) -> None:
    respx.get(URL).mock(
        side_effect=[
            page([{"id": "a"}, {"id": "b"}], has_next=True),
            page([{"id": "c"}], has_next=False),
        ]
    )

    items = [item async for item in iter_items(client, PATH, page_size=2)]

    assert [item["id"] for item in items] == ["a", "b", "c"]


@respx.mock
async def test_offset_advances_by_the_number_of_items_received(
    client: SpotifyHttpClient,
) -> None:
    route = respx.get(URL).mock(
        side_effect=[page([{"id": "a"}, {"id": "b"}], has_next=True), page([], has_next=False)]
    )

    _ = [item async for item in iter_items(client, PATH, page_size=2)]

    assert route.calls[0].request.url.params["offset"] == "0"
    assert route.calls[1].request.url.params["offset"] == "2"


@respx.mock
async def test_extra_params_are_forwarded(client: SpotifyHttpClient) -> None:
    route = respx.get(URL).mock(return_value=page([], has_next=False))

    _ = [item async for item in iter_items(client, PATH, page_size=5, params={"market": "US"})]

    assert route.calls.last.request.url.params["market"] == "US"
    assert route.calls.last.request.url.params["limit"] == "5"


@respx.mock
async def test_non_dict_items_are_skipped(client: SpotifyHttpClient) -> None:
    respx.get(URL).mock(
        return_value=httpx.Response(200, json={"items": [{"id": "a"}, None], "next": None})
    )

    items = [item async for item in iter_items(client, PATH, page_size=5)]

    assert items == [{"id": "a"}]


@respx.mock
async def test_page_size_steps_down_when_the_api_rejects_it(client: SpotifyHttpClient) -> None:
    route = respx.get(URL).mock(
        side_effect=[
            httpx.Response(400, json={"error": {"message": "limit is too large"}}),
            page([{"id": "a"}], has_next=False),
        ]
    )

    items = [item async for item in iter_items(client, PATH, page_size=50)]

    assert [item["id"] for item in items] == ["a"]
    assert route.calls[0].request.url.params["limit"] == "50"
    assert route.calls[1].request.url.params["limit"] == str(SAFE_PAGE_LIMIT)


@respx.mock
async def test_the_step_down_happens_only_once(client: SpotifyHttpClient) -> None:
    respx.get(URL).mock(return_value=httpx.Response(400, json={"error": {"message": "bad"}}))

    with pytest.raises(SpotifyApiError):
        _ = [item async for item in iter_items(client, PATH, page_size=50)]


@respx.mock
async def test_a_truncated_page_ends_the_walk(client: SpotifyHttpClient) -> None:
    route = respx.get(URL).mock(return_value=page([], has_next=True))

    items = [item async for item in iter_items(client, PATH, page_size=5)]

    assert items == []
    assert route.call_count == 1
