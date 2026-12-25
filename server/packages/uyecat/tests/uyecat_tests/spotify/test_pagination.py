from typing import Any

import pytest
import respx
from httpx import Request, Response

from uyecat.infra.spotify.client import (
    SpotifyHttpClient,
)
from uyecat.infra.spotify.errors import (
    SpotifyApiError,
)
from uyecat.infra.spotify.pagination import (
    SAFE_PAGE_LIMIT,
    iter_cursor_items,
    iter_items,
    iter_slots,
)
from uyecat_tests.spotify.conftest import (
    BASE_URL,
)

PATH = "/artists/abc/albums"
URL = f"{BASE_URL}{PATH}"


def link(offset: int) -> str:
    return f"{URL}?limit=2&offset={offset}"


def page(items: list[Any], *, following: str | None = None, total: int | None = None) -> Response:
    return Response(200, json={"items": items, "next": following, "total": total})


def offsets(route: respx.Route) -> list[str]:
    return [call.request.url.params["offset"] for call in route.calls]


async def walk(client: SpotifyHttpClient, page_size: int = 2) -> list[str]:
    return [item["id"] async for item in iter_items(client, PATH, page_size=page_size)]


@respx.mock
async def test_all_pages_are_walked(client: SpotifyHttpClient) -> None:
    respx.get(URL).mock(
        side_effect=[
            page([{"id": "a"}, {"id": "b"}], following=link(2)),
            page([{"id": "c"}]),
        ]
    )

    items = [item async for item in iter_items(client, PATH, page_size=2)]

    assert [item["id"] for item in items] == ["a", "b", "c"]


@respx.mock
async def test_offset_advances_by_the_number_of_items_received(
    client: SpotifyHttpClient,
) -> None:
    route = respx.get(URL).mock(
        side_effect=[page([{"id": "a"}, {"id": "b"}], following=link(2)), page([])]
    )

    _ = [item async for item in iter_items(client, PATH, page_size=2)]

    assert route.calls[0].request.url.params["offset"] == "0"
    assert route.calls[1].request.url.params["offset"] == "2"


@respx.mock
async def test_extra_params_are_forwarded(client: SpotifyHttpClient) -> None:
    route = respx.get(URL).mock(return_value=page([]))

    _ = [item async for item in iter_items(client, PATH, page_size=5, params={"market": "US"})]

    assert route.calls.last.request.url.params["market"] == "US"
    assert route.calls.last.request.url.params["limit"] == "5"


@respx.mock
async def test_non_dict_items_are_skipped(client: SpotifyHttpClient) -> None:
    respx.get(URL).mock(
        return_value=Response(200, json={"items": [{"id": "a"}, None], "next": None})
    )

    items = [item async for item in iter_items(client, PATH, page_size=5)]

    assert items == [{"id": "a"}]


@respx.mock
async def test_page_size_steps_down_when_the_api_rejects_it(client: SpotifyHttpClient) -> None:
    route = respx.get(URL).mock(
        side_effect=[
            Response(400, json={"error": {"message": "limit is too large"}}),
            page([{"id": "a"}]),
        ]
    )

    items = [item async for item in iter_items(client, PATH, page_size=50)]

    assert [item["id"] for item in items] == ["a"]
    assert route.calls[0].request.url.params["limit"] == "50"
    assert route.calls[1].request.url.params["limit"] == str(SAFE_PAGE_LIMIT)


@respx.mock
async def test_the_step_down_happens_only_once(client: SpotifyHttpClient) -> None:
    respx.get(URL).mock(return_value=Response(400, json={"error": {"message": "bad"}}))

    with pytest.raises(SpotifyApiError):
        _ = [item async for item in iter_items(client, PATH, page_size=50)]


@respx.mock
async def test_an_empty_page_in_the_middle_does_not_end_the_walk(
    client: SpotifyHttpClient,
) -> None:
    route = respx.get(URL).mock(
        side_effect=[
            page([{"id": "a"}, {"id": "b"}], following=link(2), total=5),
            page([], following=link(4), total=5),
            page([{"id": "e"}], total=5),
        ]
    )

    assert await walk(client) == ["a", "b", "e"]
    assert offsets(route) == ["0", "2", "4"]


@respx.mock
async def test_a_short_page_moves_on_to_where_the_next_link_points(
    client: SpotifyHttpClient,
) -> None:
    route = respx.get(URL).mock(
        side_effect=[page([{"id": "a"}], following=link(2)), page([{"id": "c"}])]
    )

    assert await walk(client) == ["a", "c"]
    assert offsets(route) == ["0", "2"]


@respx.mock
async def test_slots_keep_their_place_after_a_short_page(client: SpotifyHttpClient) -> None:
    respx.get(URL).mock(
        side_effect=[page([{"id": "a"}], following=link(2)), page([None, {"id": "d"}])]
    )

    slots = [slot async for slot in iter_slots(client, PATH, page_size=2)]

    assert slots == [(0, {"id": "a"}), (2, None), (3, {"id": "d"})]


@respx.mock
async def test_the_last_offset_of_a_link_counts(client: SpotifyHttpClient) -> None:
    """Spotify can append an offset to a link that has one already."""
    route = respx.get(URL).mock(
        side_effect=[page([{"id": "a"}], following=f"{URL}?offset=0&limit=2&offset=2"), page([])]
    )

    assert await walk(client) == ["a"]
    assert offsets(route) == ["0", "2"]


@pytest.mark.parametrize("following", [f"{URL}?cursor=x", f"{URL}?offset=soon", "http://[bad"])
@respx.mock
async def test_a_link_without_an_offset_falls_back_to_counting(
    client: SpotifyHttpClient, following: str
) -> None:
    route = respx.get(URL).mock(
        side_effect=[page([{"id": "a"}], following=following), page([{"id": "b"}])]
    )

    assert await walk(client) == ["a", "b"]
    assert offsets(route) == ["0", "1"]


@pytest.mark.parametrize(
    ("total", "requests"),
    [(None, 1), (2, 1), (6, 3)],
    ids=["no total", "past the total", "short of the total"],
)
@respx.mock
async def test_empty_pages_end_the_walk_at_the_total(
    client: SpotifyHttpClient, total: int | None, requests: int
) -> None:
    def empty(request: Request) -> Response:
        offset = int(request.url.params["offset"])
        return page([], following=link(offset + 2), total=total)

    route = respx.get(URL).mock(side_effect=empty)

    assert await walk(client) == []
    assert route.call_count == requests


@pytest.mark.parametrize("following", [link(0), f"{URL}?cursor=x"])
@respx.mock
async def test_a_link_that_leads_nowhere_new_ends_the_walk(
    client: SpotifyHttpClient, following: str
) -> None:
    route = respx.get(URL).mock(
        return_value=page([{"id": "a"}, {"id": "b"}], following=following, total=1000)
    )

    await walk(client)

    assert route.call_count <= 2


@respx.mock
async def test_stepping_down_in_the_middle_keeps_the_offset(client: SpotifyHttpClient) -> None:
    route = respx.get(URL).mock(
        side_effect=[
            page([{"id": "a"}], following=link(50)),
            Response(400, json={"error": {"message": "limit is too large"}}),
            page([{"id": "b"}], following=link(60)),
            page([{"id": "c"}]),
        ]
    )

    assert await walk(client, page_size=50) == ["a", "b", "c"]
    assert offsets(route) == ["0", "50", "50", "60"]


@respx.mock
async def test_null_items_still_count_towards_the_offset(client: SpotifyHttpClient) -> None:
    route = respx.get(URL).mock(
        side_effect=[
            page([{"id": "a"}, None], following=link(2)),
            page([None, None], following=link(4)),
            page([{"id": "b"}]),
        ]
    )

    items = [item async for item in iter_items(client, PATH, page_size=2)]

    assert [item["id"] for item in items] == ["a", "b"]
    assert [call.request.url.params["offset"] for call in route.calls] == ["0", "2", "4"]


@respx.mock
async def test_a_cursor_page_of_nulls_does_not_end_the_walk(client: SpotifyHttpClient) -> None:
    def cursor_page(items: list[Any], after: str | None) -> Response:
        return Response(
            200,
            json={
                "artists": {
                    "items": items,
                    "cursors": {"after": after},
                    "next": "x" if after else None,
                }
            },
        )

    respx.get(URL).mock(side_effect=[cursor_page([None], "1"), cursor_page([{"id": "a"}], None)])

    items = [
        item async for item in iter_cursor_items(client, PATH, page_size=1, container="artists")
    ]

    assert [item["id"] for item in items] == ["a"]
