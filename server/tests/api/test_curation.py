"""The user's own data over HTTP, and the sides of a suggestion."""

import httpx
import pytest

from tests.api.world import (
    API,
    World,
)
from uyemanager.domain.browse import (
    MatchSide,
    SideRelease,
    Stamp,
)
from uyemanager.domain.catalog import (
    ReleaseType,
)
from uyemanager.domain.curation import (
    KindCounts,
    OwnChange,
    OwnSummary,
    TagCount,
)

ONE = f"{API}/curation/artist/7"


async def test_own_data_is_set_and_read(client: httpx.AsyncClient, world: World) -> None:
    changed = await client.patch(ONE, json={"favourite": True, "note": "  mine  "})
    tagged = await client.post(f"{ONE}/tags", json={"tag": " night   bus "})
    hidden = await client.patch(ONE, json={"hidden": True})
    untagged = await client.delete(f"{ONE}/tags", params={"tag": "night bus"})

    assert changed.json() == {
        "favourite": True,
        "hidden": False,
        "tags": [],
        "note": "mine",
        "noted_at": None,
    }
    assert tagged.json()["tags"] == ["night bus"]
    assert hidden.json()["hidden"] is True
    assert untagged.json()["tags"] == []
    assert world.own.changes[-1] == OwnChange(hidden=True)
    assert (await client.get(ONE)).json()["note"] == "mine"


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("patch", ONE, {"note": "x" * 10_001}),
        ("patch", ONE, {"starred": True}),
        ("post", f"{ONE}/tags", {"tag": "x" * 51}),
        ("post", f"{ONE}/tags", {"tag": "   "}),
        ("patch", f"{API}/curation/release/7", {"favourite": True}),
    ],
)
async def test_what_cannot_be_stored_is_refused(
    client: httpx.AsyncClient, method: str, path: str, body: dict[str, object]
) -> None:
    response = await client.request(method, path, json=body)

    assert (response.status_code, response.json()["code"]) == (422, "invalid")


async def test_an_entry_the_catalog_lacks_is_not_found(client: httpx.AsyncClient) -> None:
    response = await client.get(f"{API}/curation/label/8")

    assert response.status_code == 404


async def test_the_summary_counts_entries(client: httpx.AsyncClient, world: World) -> None:
    world.own.summed = OwnSummary(
        (TagCount("Dub", KindCounts(artists=2, tracks=1)),), KindCounts(labels=1), KindCounts()
    )

    found = (await client.get(f"{API}/curation")).json()

    assert found["tags"] == [
        {"tag": "Dub", "counts": {"artists": 2, "labels": 0, "releases": 0, "tracks": 1}}
    ]
    assert found["favourites"]["labels"] == 1


async def test_lists_take_the_filters_of_own_data(client: httpx.AsyncClient, world: World) -> None:
    world.browse.answers["releases"] = {"items": [], "next_cursor": None}

    await client.get(f"{API}/releases", params={"tag": "Dub", "favourite": True, "hidden": True})

    ((_, args),) = world.browse.calls
    own = args[0].own
    assert (own.tag, own.favourite, own.hidden) == ("Dub", True, True)


async def test_one_side_of_a_suggestion_is_described(
    client: httpx.AsyncClient, world: World
) -> None:
    world.browse.answers["side"] = MatchSide(
        entry_id=7,
        name="Burial",
        stamp=Stamp(),
        releases=1,
        sample=(SideRelease(3, "Untrue", ReleaseType.album, 2007, "Burial"),),
        countries=("UK",),
    )

    found = await client.get(f"{API}/matches/side", params={"kind": "artist", "key": "discogs:77"})
    bad = await client.get(f"{API}/matches/side", params={"kind": "artist", "key": "nothing"})

    assert found.json()["sample"][0]["title"] == "Untrue"
    assert found.json()["countries"] == ["UK"]
    assert bad.status_code == 422
    world.browse.answers["side"] = None
    gone = await client.get(f"{API}/matches/side", params={"kind": "artist", "key": "discogs:1"})
    assert gone.status_code == 404
