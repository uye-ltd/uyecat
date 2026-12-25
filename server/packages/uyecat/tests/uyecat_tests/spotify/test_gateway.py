import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
import pytest
import respx

from uyecat.domain.errors import (
    ArtistNotFoundError,
)
from uyecat.domain.models import (
    AlbumGroup,
    EntityType,
)
from uyecat.infra.spotify.client import (
    SpotifyHttpClient,
)
from uyecat.infra.spotify.errors import (
    SpotifyApiError,
)
from uyecat.infra.spotify.gateway import (
    SpotifyCatalogGateway,
)
from uyecat_tests.spotify.conftest import (
    BASE_URL,
)

Fixture = Callable[[str], dict[str, Any]]

ARTIST_ID = "4Z8W4fKeB5YxbusRsdQVPb"
ALBUM_ID = "6dVIqQ8qmQ5GBnJ9shOYGE"
TRACK_IDS = ("0000000000000000000101", "0000000000000000000102")


@pytest.fixture
def gateway(client: SpotifyHttpClient) -> SpotifyCatalogGateway:
    return SpotifyCatalogGateway(client, market="US", album_page_size=50, track_page_size=50)


@pytest.fixture
def batching_gateway(client: SpotifyHttpClient) -> SpotifyCatalogGateway:
    return SpotifyCatalogGateway(client, market="US", allow_deprecated=True)


@respx.mock
async def test_get_artist_returns_the_entity_and_its_raw_payload(
    gateway: SpotifyCatalogGateway, spotify_fixture: Fixture
) -> None:
    payload = spotify_fixture("artist")
    respx.get(f"{BASE_URL}/artists/{ARTIST_ID}").mock(
        return_value=httpx.Response(200, json=payload)
    )

    fetched = await gateway.get_artist(ARTIST_ID)

    assert fetched.value.name == "Radiohead"
    assert fetched.raw.entity_type is EntityType.artist
    assert fetched.raw.endpoint == f"/artists/{ARTIST_ID}"
    assert fetched.raw.entity_source_id.value == ARTIST_ID
    assert fetched.raw.payload == payload


@respx.mock
async def test_configured_market_is_sent(
    gateway: SpotifyCatalogGateway, spotify_fixture: Fixture
) -> None:
    route = respx.get(f"{BASE_URL}/artists/{ARTIST_ID}").mock(
        return_value=httpx.Response(200, json=spotify_fixture("artist"))
    )

    await gateway.get_artist(ARTIST_ID)

    assert route.calls.last.request.url.params["market"] == "US"


@respx.mock
async def test_search_maps_the_paged_result(
    gateway: SpotifyCatalogGateway, spotify_fixture: Fixture
) -> None:
    respx.get(f"{BASE_URL}/search").mock(
        return_value=httpx.Response(200, json=spotify_fixture("search_artists"))
    )

    artists = await gateway.search_artists("radiohead", limit=1)

    assert [artist.source_id.value for artist in artists] == [ARTIST_ID]


def search_answers(found: list[str], *, page_cap: int) -> Callable[[httpx.Request], httpx.Response]:
    """Serve *found* by offset, at most *page_cap* at a time, with a null ``next`` throughout."""

    def respond(request: httpx.Request) -> httpx.Response:
        params = request.url.params
        offset, limit = int(params["offset"]), min(int(params["limit"]), page_cap)
        items = [{"id": artist_id, "name": artist_id} for artist_id in found]
        page = {"items": items[offset : offset + limit], "next": None, "total": limit}
        return httpx.Response(200, json={"artists": page})

    return respond


@respx.mock
async def test_search_pages_on_until_it_has_the_limit(gateway: SpotifyCatalogGateway) -> None:
    """The API may answer with ten results whatever limit was asked for."""
    found = [f"artist-{n}" for n in range(40)]
    route = respx.get(f"{BASE_URL}/search").mock(side_effect=search_answers(found, page_cap=10))

    artists = await gateway.search_artists("radio", limit=25)

    assert [artist.source_id.value for artist in artists] == found[:25]
    assert [call.request.url.params["offset"] for call in route.calls] == ["0", "10", "20"]


@respx.mock
async def test_search_ends_where_the_results_do(gateway: SpotifyCatalogGateway) -> None:
    found = [*(f"artist-{n}" for n in range(10)), "artist-0", "artist-10"]
    route = respx.get(f"{BASE_URL}/search").mock(side_effect=search_answers(found, page_cap=10))

    artists = await gateway.search_artists("radio", limit=50)

    assert [artist.source_id.value for artist in artists] == [f"artist-{n}" for n in range(11)]
    assert route.call_count == 3


@respx.mock
async def test_a_full_first_page_costs_one_request(gateway: SpotifyCatalogGateway) -> None:
    route = respx.get(f"{BASE_URL}/search").mock(side_effect=search_answers(["a"], page_cap=10))

    assert len(await gateway.search_artists("a", limit=1)) == 1
    assert route.call_count == 1


@respx.mock
async def test_search_never_asks_past_the_offset_cap(gateway: SpotifyCatalogGateway) -> None:
    """Endless hits without an id must not keep the search going."""
    route = respx.get(f"{BASE_URL}/search").mock(
        return_value=httpx.Response(200, json={"artists": {"items": [{"name": "?"}] * 10}})
    )

    assert await gateway.search_artists("nobody", limit=50) == []
    assert route.calls.last.request.url.params["offset"] == "990"


@respx.mock
async def test_search_steps_down_to_the_spec_limit_when_refused(
    gateway: SpotifyCatalogGateway,
) -> None:
    found = [f"artist-{n}" for n in range(15)]
    answer = search_answers(found, page_cap=10)

    def respond(request: httpx.Request) -> httpx.Response:
        if int(request.url.params["limit"]) > 10:
            return httpx.Response(400, json={"error": {"message": "limit"}})
        return answer(request)

    route = respx.get(f"{BASE_URL}/search").mock(side_effect=respond)

    artists = await gateway.search_artists("radiohead", limit=50)

    assert len(artists) == 15
    assert [call.request.url.params["limit"] for call in route.calls] == ["50", "10", "10", "10"]


@respx.mock
async def test_empty_search_result_is_handled(gateway: SpotifyCatalogGateway) -> None:
    respx.get(f"{BASE_URL}/search").mock(return_value=httpx.Response(200, json={}))

    assert await gateway.search_artists("nobody", limit=10) == []


def album_listing(groups: dict[str, list[str]]) -> Callable[[httpx.Request], httpx.Response]:
    """Serve each group's albums the way the current API does, without ``album_group``."""

    def respond(request: httpx.Request) -> httpx.Response:
        ids = groups[request.url.params["include_groups"]]
        items = [{"id": album_id, "album_type": "album"} for album_id in ids]
        return httpx.Response(200, json={"items": items, "next": None})

    return respond


@respx.mock
async def test_each_group_is_walked_by_itself_and_names_its_albums(
    gateway: SpotifyCatalogGateway,
) -> None:
    """The listing need not say which group an album is in, and its type cannot tell."""
    route = respx.get(f"{BASE_URL}/artists/{ARTIST_ID}/albums").mock(
        side_effect=album_listing({"album": ["own"], "appears_on": ["guest"]})
    )

    links = [
        link
        async for link in gateway.iter_artist_albums(
            ARTIST_ID, [AlbumGroup.album, AlbumGroup.appears_on]
        )
    ]

    assert [(link.album_source_id.value, link.album_group) for link in links] == [
        ("own", AlbumGroup.album),
        ("guest", AlbumGroup.appears_on),
    ]
    assert route.call_count == 2


@respx.mock
async def test_an_album_in_two_groups_is_the_artists_own_whatever_the_order_asked(
    gateway: SpotifyCatalogGateway,
) -> None:
    route = respx.get(f"{BASE_URL}/artists/{ARTIST_ID}/albums").mock(
        side_effect=album_listing({"single": ["both"], "appears_on": ["both", "guest"]})
    )
    groups = [AlbumGroup.appears_on, AlbumGroup.single, AlbumGroup.appears_on]

    links = [link async for link in gateway.iter_artist_albums(ARTIST_ID, groups)]

    assert [(link.album_source_id.value, link.album_group) for link in links] == [
        ("both", AlbumGroup.single),
        ("guest", AlbumGroup.appears_on),
    ]
    assert route.call_count == 2


@respx.mock
async def test_duplicate_albums_across_pages_are_yielded_once(
    gateway: SpotifyCatalogGateway, spotify_fixture: Fixture
) -> None:
    first = spotify_fixture("artist_albums_page")
    first["next"] = "https://api.spotify.com/v1/next"
    second = spotify_fixture("artist_albums_page")
    second["next"] = None
    respx.get(f"{BASE_URL}/artists/{ARTIST_ID}/albums").mock(
        side_effect=[httpx.Response(200, json=first), httpx.Response(200, json=second)]
    )

    links = [link async for link in gateway.iter_artist_albums(ARTIST_ID, [AlbumGroup.album])]

    assert len({link.album_source_id.value for link in links}) == len(links) == 2


@respx.mock
async def test_albums_are_fetched_one_by_one_by_default(
    gateway: SpotifyCatalogGateway, spotify_fixture: Fixture
) -> None:
    album = spotify_fixture("album")
    respx.get(f"{BASE_URL}/albums/{ALBUM_ID}").mock(return_value=httpx.Response(200, json=album))
    respx.get(f"{BASE_URL}/albums/other").mock(return_value=httpx.Response(200, json=album))

    fetched = await gateway.get_albums([ALBUM_ID, "other"])

    assert len(fetched) == 2
    assert fetched[0].value.label == "XL Recordings"
    assert fetched[0].raw.entity_type is EntityType.album


@respx.mock
async def test_a_missing_album_is_skipped_rather_than_fatal(
    gateway: SpotifyCatalogGateway, spotify_fixture: Fixture
) -> None:
    respx.get(f"{BASE_URL}/albums/{ALBUM_ID}").mock(
        return_value=httpx.Response(200, json=spotify_fixture("album"))
    )
    respx.get(f"{BASE_URL}/albums/gone").mock(return_value=httpx.Response(404, json={}))

    fetched = await gateway.get_albums([ALBUM_ID, "gone"])

    assert [item.value.source_id.value for item in fetched] == [ALBUM_ID]


type SingularRead = Callable[[SpotifyCatalogGateway, list[str]], Awaitable[object]]

SINGULAR_READS = pytest.mark.parametrize(
    ("kind", "read"),
    [
        ("albums", lambda gateway, ids: gateway.get_albums(ids)),
        ("tracks", lambda gateway, ids: gateway.get_tracks(ids)),
    ],
    ids=["albums", "tracks"],
)


class HangingRead:
    """A response that never comes, and a note of whether the request was given up."""

    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.cancelled = False

    async def __call__(self, _: httpx.Request) -> httpx.Response:
        self.started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        raise AssertionError("unreachable")


@SINGULAR_READS
@respx.mock
async def test_the_first_failure_cancels_the_other_reads(
    gateway: SpotifyCatalogGateway, kind: str, read: SingularRead
) -> None:
    hanging = HangingRead()

    async def refuse(_: httpx.Request) -> httpx.Response:
        await hanging.started.wait()
        return httpx.Response(400, json={"error": {"message": "bad id"}})

    respx.get(f"{BASE_URL}/{kind}/slow").mock(side_effect=hanging)
    respx.get(f"{BASE_URL}/{kind}/bad").mock(side_effect=refuse)

    with pytest.raises(SpotifyApiError, match="bad id"):
        await read(gateway, ["slow", "bad"])

    assert hanging.cancelled


@SINGULAR_READS
@respx.mock
async def test_cancelling_the_batch_cancels_its_reads(
    gateway: SpotifyCatalogGateway, kind: str, read: SingularRead
) -> None:
    hanging = HangingRead()
    respx.get(f"{BASE_URL}/{kind}/slow").mock(side_effect=hanging)
    batch = asyncio.ensure_future(read(gateway, ["slow"]))
    await hanging.started.wait()

    batch.cancel()

    with pytest.raises(asyncio.CancelledError):
        await batch
    assert hanging.cancelled


@respx.mock
async def test_album_tracks_are_paged_and_bound_to_the_album(
    gateway: SpotifyCatalogGateway, spotify_fixture: Fixture
) -> None:
    respx.get(f"{BASE_URL}/albums/{ALBUM_ID}/tracks").mock(
        return_value=httpx.Response(200, json=spotify_fixture("album_tracks_page"))
    )

    tracks = [item async for item in gateway.iter_album_tracks(ALBUM_ID)]

    assert [item.value.source_id.value for item in tracks] == list(TRACK_IDS)
    assert {item.value.album_source_id.value for item in tracks} == {ALBUM_ID}
    assert all(item.value.external_ids.isrc is None for item in tracks)


@respx.mock
async def test_local_tracks_are_dropped(gateway: SpotifyCatalogGateway) -> None:
    respx.get(f"{BASE_URL}/albums/{ALBUM_ID}/tracks").mock(
        return_value=httpx.Response(
            200, json={"items": [{"name": "Local", "is_local": True}], "next": None}
        )
    )

    assert [item async for item in gateway.iter_album_tracks(ALBUM_ID)] == []


@respx.mock
async def test_full_tracks_supply_the_isrc(
    gateway: SpotifyCatalogGateway, spotify_fixture: Fixture
) -> None:
    for track_id in TRACK_IDS:
        respx.get(f"{BASE_URL}/tracks/{track_id}").mock(
            return_value=httpx.Response(200, json=spotify_fixture(f"track_{track_id}"))
        )

    fetched = await gateway.get_tracks(list(TRACK_IDS))

    assert {item.value.external_ids.isrc for item in fetched} == {"GBAYE9700001", "GBAYE9700002"}
    assert all(item.raw.entity_type is EntityType.track for item in fetched)


@respx.mock
async def test_a_missing_track_is_skipped(
    gateway: SpotifyCatalogGateway, spotify_fixture: Fixture
) -> None:
    respx.get(f"{BASE_URL}/tracks/{TRACK_IDS[0]}").mock(
        return_value=httpx.Response(200, json=spotify_fixture(f"track_{TRACK_IDS[0]}"))
    )
    respx.get(f"{BASE_URL}/tracks/gone").mock(return_value=httpx.Response(404, json={}))

    fetched = await gateway.get_tracks([TRACK_IDS[0], "gone"])

    assert [item.value.source_id.value for item in fetched] == [TRACK_IDS[0]]


@respx.mock
async def test_batch_endpoints_are_used_when_allowed(
    batching_gateway: SpotifyCatalogGateway, spotify_fixture: Fixture
) -> None:
    route = respx.get(f"{BASE_URL}/albums").mock(
        return_value=httpx.Response(200, json={"albums": [spotify_fixture("album")]})
    )

    fetched = await batching_gateway.get_albums([ALBUM_ID, "other"])

    assert [item.value.source_id.value for item in fetched] == [ALBUM_ID]
    assert route.calls.last.request.url.params["ids"] == f"{ALBUM_ID},other"


@respx.mock
async def test_null_entries_in_a_batch_are_skipped(
    batching_gateway: SpotifyCatalogGateway, spotify_fixture: Fixture
) -> None:
    respx.get(f"{BASE_URL}/albums").mock(
        return_value=httpx.Response(200, json={"albums": [None, spotify_fixture("album")]})
    )

    fetched = await batching_gateway.get_albums([ALBUM_ID, "other"])

    assert [item.value.source_id.value for item in fetched] == [ALBUM_ID]


@respx.mock
async def test_a_retired_batch_endpoint_falls_back_to_singular_reads(
    batching_gateway: SpotifyCatalogGateway, spotify_fixture: Fixture
) -> None:
    batch = respx.get(f"{BASE_URL}/albums").mock(return_value=httpx.Response(403, json={}))
    single = respx.get(f"{BASE_URL}/albums/{ALBUM_ID}").mock(
        return_value=httpx.Response(200, json=spotify_fixture("album"))
    )
    respx.get(f"{BASE_URL}/albums/other").mock(
        return_value=httpx.Response(200, json=spotify_fixture("album"))
    )

    fetched = await batching_gateway.get_albums([ALBUM_ID, "other"])

    assert len(fetched) == 2
    assert single.called

    # The fallback sticks for the rest of the run.
    await batching_gateway.get_albums([ALBUM_ID, "other"])
    assert batch.call_count == 1


@respx.mock
async def test_batched_tracks_are_mapped(
    batching_gateway: SpotifyCatalogGateway, spotify_fixture: Fixture
) -> None:
    payloads = [spotify_fixture(f"track_{track_id}") for track_id in TRACK_IDS]
    route = respx.get(f"{BASE_URL}/tracks").mock(
        return_value=httpx.Response(200, json={"tracks": payloads})
    )

    fetched = await batching_gateway.get_tracks(list(TRACK_IDS))

    assert [item.value.source_id.value for item in fetched] == list(TRACK_IDS)
    assert route.calls.last.request.url.params["ids"] == ",".join(TRACK_IDS)


@respx.mock
async def test_a_single_id_never_uses_the_batch_endpoint(
    batching_gateway: SpotifyCatalogGateway, spotify_fixture: Fixture
) -> None:
    single = respx.get(f"{BASE_URL}/albums/{ALBUM_ID}").mock(
        return_value=httpx.Response(200, json=spotify_fixture("album"))
    )

    await batching_gateway.get_albums([ALBUM_ID])

    assert single.called


@respx.mock
async def test_an_unknown_artist_is_a_domain_error(gateway: SpotifyCatalogGateway) -> None:
    respx.get(f"{BASE_URL}/artists/gone").mock(return_value=httpx.Response(404, json={}))

    with pytest.raises(ArtistNotFoundError, match="gone"):
        await gateway.get_artist("gone")


@respx.mock
async def test_an_unexpected_answer_is_an_api_error(gateway: SpotifyCatalogGateway) -> None:
    """Not a pydantic error: callers step over a bad artist only if the domain knows the failure."""
    respx.get(f"{BASE_URL}/artists/odd").mock(
        return_value=httpx.Response(200, json={"id": "odd", "name": ["not", "text"]})
    )

    with pytest.raises(SpotifyApiError, match="unexpected response shape: name"):
        await gateway.get_artist("odd")


@respx.mock
async def test_a_null_among_an_albums_tracks_leaves_it_incomplete(
    gateway: SpotifyCatalogGateway, spotify_fixture: Fixture
) -> None:
    """The total stays, so the short list is paged for rather than taken as complete."""
    payload = spotify_fixture("album")
    payload["tracks"]["items"][0] = None
    respx.get(f"{BASE_URL}/albums/{ALBUM_ID}").mock(return_value=httpx.Response(200, json=payload))

    [fetched] = await gateway.get_albums([ALBUM_ID])

    total = fetched.value.tracks_total
    assert total is not None
    assert len(fetched.value.tracks) == total - 1
