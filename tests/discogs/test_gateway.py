import traceback

import httpx
import pytest
import respx

from tests.conftest import make_discogs_settings
from tests.discogs.conftest import BASE_URL, FROZEN_NOW, load
from uyecat.domain.discogs import DiscogsEntityType, DiscogsTarget
from uyecat.infra.discogs.client import DiscogsHttpClient
from uyecat.infra.discogs.errors import (
    DiscogsApiError,
    DiscogsAuthError,
    DiscogsNotFoundError,
)
from uyecat.infra.discogs.gateway import DiscogsApiGateway


@respx.mock
async def test_artist_keeps_the_raw_payload(gateway: DiscogsApiGateway) -> None:
    body = load("artist")
    respx.get(f"{BASE_URL}/artists/45").mock(return_value=httpx.Response(200, json=body))

    fetched = await gateway.get_artist(45)

    assert (fetched.value.id, fetched.value.name) == (45, "Aphex Twin")
    assert fetched.value.real_name == "Richard David James"
    assert fetched.raw.entity_type is DiscogsEntityType.artist
    assert fetched.raw.endpoint == "/artists/45"
    assert fetched.raw.payload == body
    assert fetched.raw.fetched_at == FROZEN_NOW


@respx.mock
async def test_label_has_a_parent(gateway: DiscogsApiGateway) -> None:
    respx.get(f"{BASE_URL}/labels/9").mock(return_value=httpx.Response(200, json=load("label")))

    label = (await gateway.get_label(9)).value

    assert (label.id, label.name) == (1038614, "Warp (3)")  # the raw name, suffix included
    assert (label.parent_label_id, label.parent_label_name) == (1, "Parent Records")


@respx.mock
async def test_release_is_mapped_with_children(gateway: DiscogsApiGateway) -> None:
    respx.get(f"{BASE_URL}/releases/4950798").mock(
        return_value=httpx.Response(200, json=load("release"))
    )

    fetched = await gateway.get_release(4950798)

    assert fetched is not None
    release = fetched.value
    assert (release.id, release.master_id, release.year) == (4950798, 21491, 1997)
    assert release.artists[0].name == "Radiohead"
    assert not release.artists[0].is_extra
    assert [a.is_extra for a in release.artists].count(True) == 2
    assert release.labels[0].catno
    assert release.formats[0].qty == 2
    assert release.formats[0].descriptions == ("LP", "Album")
    assert [i.type for i in release.identifiers][:2] == ["Barcode", "Barcode"]
    assert release.tracks[0].type == "heading"
    assert fetched.raw.entity_type is DiscogsEntityType.release


@respx.mock
@pytest.mark.parametrize("method", ["get_release", "get_master"])
async def test_404_on_a_release_or_master_is_none(gateway: DiscogsApiGateway, method: str) -> None:
    respx.get(url__regex=rf"{BASE_URL}/(releases|masters)/\d+").mock(
        return_value=httpx.Response(404, json={"message": "not found"})
    )

    assert await getattr(gateway, method)(1) is None


@respx.mock
async def test_404_on_an_artist_raises(gateway: DiscogsApiGateway) -> None:
    respx.get(f"{BASE_URL}/artists/1").mock(
        return_value=httpx.Response(404, json={"message": "not found"})
    )

    with pytest.raises(DiscogsNotFoundError):
        await gateway.get_artist(1)


@respx.mock
async def test_master_is_mapped(gateway: DiscogsApiGateway) -> None:
    respx.get(f"{BASE_URL}/masters/21491").mock(
        return_value=httpx.Response(200, json=load("master"))
    )

    fetched = await gateway.get_master(21491)

    assert fetched is not None
    assert (fetched.value.id, fetched.value.main_release_id) == (21491, 4950798)


@respx.mock
async def test_artist_listing_splits_masters_from_releases_and_keeps_roles(
    gateway: DiscogsApiGateway,
) -> None:
    route = respx.get(f"{BASE_URL}/artists/45/releases").mock(
        return_value=httpx.Response(200, json=load("artist_releases"))
    )

    page = await gateway.artist_releases_page(45, 1, per_page=500)

    assert page is not None
    assert (page.page, page.total_pages) == (1, 2)
    assert route.calls.last.request.url.params["per_page"] == "100"  # the API's maximum
    assert len(page.masters) == 2
    assert [m.id for m in page.masters] == [258478, 870]
    assert page.masters[0].main_release_id == 63114
    assert {r.id for r in page.releases}.isdisjoint({m.id for m in page.masters})
    assert sorted(r.role for r in page.releases) == ["Appearance", "Main"]


@respx.mock
async def test_label_listing_has_only_releases(gateway: DiscogsApiGateway) -> None:
    respx.get(f"{BASE_URL}/labels/2294/releases").mock(
        return_value=httpx.Response(200, json=load("label_releases"))
    )

    page = await gateway.label_releases_page(2294, 2)

    assert page is not None
    assert page.masters == ()
    assert page.releases[0].id == 91212
    assert page.releases[0].year == 1994


@respx.mock
async def test_master_versions_are_releases(gateway: DiscogsApiGateway) -> None:
    respx.get(f"{BASE_URL}/masters/21491/versions").mock(
        return_value=httpx.Response(200, json=load("master_versions"))
    )

    page = await gateway.master_versions_page(21491, 1)

    assert page is not None
    assert page.masters == ()
    assert page.releases[0].id == 7672661
    assert page.releases[0].year == 1997


@respx.mock
async def test_a_page_past_the_end_is_none(gateway: DiscogsApiGateway) -> None:
    respx.get(f"{BASE_URL}/artists/45/releases").mock(
        return_value=httpx.Response(404, json={"message": "outside"})
    )

    assert await gateway.artist_releases_page(45, 99) is None


@respx.mock
async def test_search_sends_the_query_and_type(gateway: DiscogsApiGateway) -> None:
    route = respx.get(f"{BASE_URL}/database/search").mock(
        return_value=httpx.Response(200, json=load("search_artist"))
    )

    hits = await gateway.search(DiscogsTarget.artist, "Aphex Twin", limit=1)

    params = route.calls.last.request.url.params
    assert (params["q"], params["type"]) == ("Aphex Twin", "artist")
    assert [h.id for h in hits] == [45]
    assert hits[0].kind is DiscogsTarget.artist


@respx.mock
async def test_search_without_a_token_fails_before_any_request(
    http: httpx.AsyncClient,
) -> None:
    route = respx.get(f"{BASE_URL}/database/search")
    anonymous = DiscogsApiGateway(DiscogsHttpClient(http, make_discogs_settings()))

    with pytest.raises(DiscogsAuthError, match="UYECAT_DISCOGS_TOKEN"):
        await anonymous.search(DiscogsTarget.label, "Warp")

    assert route.call_count == 0


@respx.mock
async def test_null_text_fields_read_as_empty(gateway: DiscogsApiGateway) -> None:
    payload = load("release")
    payload |= {"country": None, "released": None, "extraartists": None}
    payload["labels"] = [{"id": 1, "name": "Label", "catno": None}]
    respx.get(url__regex=r".*/releases/\d+$").respond(json=payload)

    fetched = await gateway.get_release(payload["id"])

    assert fetched is not None
    assert fetched.value.country == ""
    assert fetched.value.labels[0].catno == ""
    # The stored response stays verbatim.
    assert fetched.raw.payload["country"] is None


@respx.mock
async def test_an_unexpected_shape_is_an_api_error(gateway: DiscogsApiGateway) -> None:
    respx.get(url__regex=r".*/releases/\d+$").respond(json={"id": 5, "artists": "nobody"})

    with pytest.raises(DiscogsApiError, match="unexpected response shape: artists"):
        await gateway.get_release(5)


@respx.mock
async def test_the_traceback_of_an_unexpected_shape_does_not_quote_the_answer(
    gateway: DiscogsApiGateway,
) -> None:
    """The scrape logs it with ``log.exception``, and Discogs data must not be shown."""
    respx.get(url__regex=r".*/releases/\d+$").respond(
        json={
            "id": "stored content",
            "artists": "stored content",
            "tracklist": [{"title": ["stored content"]}],
            "formats": [{"qty": ["stored content"], "descriptions": {"stored content": 1}}],
        }
    )

    with pytest.raises(DiscogsApiError) as caught:
        await gateway.get_release(5)

    logged = "".join(traceback.format_exception(caught.value))
    assert "ReleaseSchema" in logged  # the validation error is in the chain
    assert "stored content" not in logged
