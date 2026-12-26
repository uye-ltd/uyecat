"""Requests about the collection: what goes in, what comes out, which status an error gets."""

from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from tests.api.world import (
    API,
    World,
)
from uyemanager.domain.browse import (
    ArtistLibrary,
    Collected,
    CollectionState,
    EntryDetail,
    EntryFacts,
    EntryFilter,
    EntryItem,
    EntrySort,
    InvalidCursorError,
    LibraryRelation,
    LibrarySummary,
    LinkRecord,
    Named,
    Page,
    RawRecord,
    ReleaseFilter,
    ReleaseItem,
    ReleaseSort,
    SearchResults,
    SourceCoverage,
    Stamp,
    Statistics,
    TableSize,
    WalkFacts,
)
from uyemanager.domain.catalog import (
    CatalogKind,
    CatalogSource,
    CreditRole,
    ReleaseType,
    SourceKey,
)
from uyemanager.domain.curation import (
    OwnFilter,
)

WHEN = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)
S, D = CatalogSource.spotify, CatalogSource.discogs
STAMP = Stamp((S, D), WHEN)
FETCHED = "2026-01-02T03:04:00Z"
BURIAL = Named(7, "Burial", STAMP)
FACTS = EntryFacts(
    entry=BURIAL,
    added_at=WHEN,
    release_counts={ReleaseType.album: 2},
    appearances=1,
    library=LibraryRelation(followed=True, saved_albums=1, saved_tracks=3),
    links=(
        LinkRecord(
            CatalogKind.artist,
            SourceKey(D, "77"),
            "name",
            0.9,
            "auto",
            matched=SourceKey(S, "4" * 22),
            name="Burial (2)",
            fetched_at=WHEN,
        ),
    ),
    walks=(
        WalkFacts(SourceKey(D, "77"), stored=3, listed=5, missing=2, started=True, subject="77"),
    ),
    known={D: 3, S: 2},
)


async def test_artists_are_listed_as_asked(client: httpx.AsyncClient, world: World) -> None:
    world.browse.answers["entries"] = Page(
        [
            EntryItem(
                BURIAL,
                WHEN,
                releases=2,
                collected=Collected.some,
                library=LibraryRelation(followed=True),
                coverage=(SourceCoverage(D, CollectionState.partial, 3, 5, 2, known=4),),
            )
        ],
        "next",
    )

    found = await client.get(
        f"{API}/artists",
        params={
            "q": "bur",
            "source": "discogs",
            "library": "followed",
            "collected": "some",
            "sort": "releases",
            "cursor": "before",
            "limit": 1,
        },
    )

    assert found.status_code == 200, found.text
    assert found.json() == {
        "items": [
            {
                "marks": {"favourite": False, "hidden": False, "tags": [], "noted": False},
                "entry": {
                    "id": 7,
                    "name": "Burial",
                    "sources": ["spotify", "discogs"],
                    "discogs_fetched_at": FETCHED,
                },
                "added_at": FETCHED,
                "releases": 2,
                "collected": "some",
                "library": {
                    "followed": True,
                    "saved_albums": 0,
                    "saved_tracks": 0,
                    "followed_before": False,
                    "saved_albums_before": 0,
                    "saved_tracks_before": 0,
                },
                "coverage": [
                    {
                        "source": "discogs",
                        "state": "partial",
                        "stored": 3,
                        "listed": 5,
                        "missing": 2,
                        "known": 4,
                    }
                ],
            }
        ],
        "next_cursor": "next",
    }
    where = EntryFilter("bur", D, ArtistLibrary.followed, Collected.some)
    assert world.browse.calls == [
        ("entries", (CatalogKind.artist, where, EntrySort.releases, "before", 1))
    ]


async def test_an_artist_says_what_can_be_collected(
    client: httpx.AsyncClient, world: World
) -> None:
    world.browse.answers["entry"] = FACTS

    shown = (await client.get(f"{API}/artists/7")).json()

    assert shown["release_counts"] == {"album": 2}
    assert shown["links"][0]["key"] == "discogs:77"
    assert shown["links"][0]["decide"]["second"] == "spotify:" + "4" * 22
    states = {item["source"]: item for item in shown["completeness"]}
    assert (states["discogs"]["state"], states["discogs"]["releases_missing"]) == ("partial", 2)
    assert (states["spotify"]["releases_known"], states["discogs"]["releases_known"]) == (2, 3)
    assert states["spotify"]["state"] == "unlinked"
    assert states["discogs"]["job"]["goal"] == "artist_releases"
    assert EntryDetail(FACTS, ()).facts is FACTS


async def test_releases_are_listed_as_asked(client: httpx.AsyncClient, world: World) -> None:
    item = ReleaseItem(
        1, "Untrue", ReleaseType.album, 2007, WHEN, (BURIAL,), 2, saved=True, stamp=STAMP
    )
    world.browse.answers["releases"] = Page([item])

    found = await client.get(
        f"{API}/releases",
        params={
            "type": "album",
            "saved": "true",
            "year_from": 2000,
            "year_to": 2010,
            "artist_id": 7,
            "role": "main",
            "label_id": 3,
            "sort": "year",
        },
    )

    assert found.status_code == 200, found.text
    assert found.json()["items"][0]["discogs_fetched_at"] == FETCHED
    where = ReleaseFilter(
        saved=True,
        type=ReleaseType.album,
        year_from=2000,
        year_to=2010,
        artist_id=7,
        role=CreditRole.main,
        label_id=3,
    )
    assert world.browse.calls == [("releases", (where, ReleaseSort.year, None, 50))]


@pytest.mark.parametrize(
    "path",
    [
        "artists",
        "labels",
        "releases",
        "tracks",
        "library/artists",
        "library/albums",
        "library/tracks",
        "library/playlists",
    ],
)
async def test_lists_bound_the_page_and_refuse_a_wrong_cursor(
    client: httpx.AsyncClient, world: World, path: str
) -> None:
    name = path.replace("library/", "library.").replace("library.artists", "library.followed")
    name = {"artists": "entries", "labels": "entries"}.get(name, name)
    world.browse.answers[name] = InvalidCursorError("this cursor is not of this list")

    assert (await client.get(f"{API}/{path}?limit=201")).status_code == 422
    assert (await client.get(f"{API}/{path}?limit=0")).status_code == 422
    refused = await client.get(f"{API}/{path}?cursor=nonsense")
    assert refused.status_code == 422, refused.text
    assert refused.headers["content-type"] == "application/problem+json"


@pytest.mark.parametrize(
    "path",
    [
        "artists/1",
        "artists/1/collaborators",
        "labels/1",
        "labels/1/artists",
        "releases/1",
        "tracks/1",
        "library/playlists/x",
        "library/playlists/x/tracks",
        "records/entry?kind=artist&key=discogs:1",
        "records?kind=release&key=discogs:1",
    ],
)
async def test_what_is_not_there_is_not_found(client: httpx.AsyncClient, path: str) -> None:
    response = await client.get(f"{API}/{path}")

    assert response.status_code == 404, response.text


@pytest.mark.parametrize(
    "path",
    [
        "artists/0",
        "artists?q=",
        "artists?q=%00",
        "releases?year_from=-1",
        "search",
        "search?q=a&limit=21",
        "records?kind=release&key=nothing",
        "records/entry?kind=release&key=discogs:1",
    ],
)
async def test_what_cannot_be_asked_is_refused(client: httpx.AsyncClient, path: str) -> None:
    response = await client.get(f"{API}/{path}")

    assert response.status_code == 422, response.text


async def test_the_other_readings(client: httpx.AsyncClient, world: World) -> None:
    answers: dict[str, Any] = {
        "search": SearchResults(artists=[BURIAL]),
        "library.summary": LibrarySummary(followed_artists=3),
        "lookup": 5,
        "raw": [RawRecord("/releases/1", WHEN, 9, {"id": 1})],
        "statistics": Statistics(
            100,
            (TableSize("catalog", "artists", 5, 10), TableSize("catalog", "labels", None, 4)),
            {CatalogKind.artist: {D: 2}},
        ),
    }
    world.browse.answers.update(answers)

    assert (await client.get(f"{API}/search?q=burial")).json()["artists"][0]["name"] == "Burial"
    assert (await client.get(f"{API}/library")).json()["followed_artists"] == 3
    entry = await client.get(f"{API}/records/entry?kind=artist&key=discogs:77")
    assert entry.json() == {"kind": "artist", "id": 5}
    raw = (await client.get(f"{API}/records?kind=release&key=discogs:1")).json()
    assert raw["items"][0]["data"] == {"id": 1}
    stats = (await client.get(f"{API}/statistics")).json()
    assert stats["schemas"] == [{"name": "catalog", "rows": 5, "bytes": 14}]
    assert stats["tables"][0]["schema"] == "catalog"
    assert stats["records"] == {"artist": {"discogs": 2}}
    assert "due" in stats["build"]


@pytest.mark.parametrize(
    ("path", "answer", "call"),
    [
        ("artists/1/collaborators", "collaborators", (1, None, 50)),
        ("labels/1/artists", "label_artists", (1, None, 50)),
        ("labels?saved=true", "entries", None),
        ("tracks?q=a", "tracks", ("a", OwnFilter(), None, 50)),
        ("library/artists", "library.followed", (False, None, 50)),
        ("library/albums", "library.albums", (False, None, 50)),
        ("library/tracks", "library.tracks", (False, None, 50)),
        ("library/playlists", "library.playlists", (False, None, 50)),
        ("library/tracks?past=true", "library.tracks", (True, None, 50)),
        ("library/playlists/x/tracks", "library.playlist_tracks", ("x", None, 100)),
    ],
)
async def test_every_list_answers_a_page(
    client: httpx.AsyncClient,
    world: World,
    path: str,
    answer: str,
    call: tuple[Any, ...] | None,
) -> None:
    world.browse.answers |= {answer: Page([]), "exists": True, "library.playlist": object()}

    response = await client.get(f"{API}/{path}")

    assert response.json() == {"items": [], "next_cursor": None}
    if call:
        assert world.browse.calls[-1] == (answer, call)


async def test_the_collection_needs_a_login(world: World, client: httpx.AsyncClient) -> None:
    del client.headers["Authorization"]

    for path in ("artists", "library", "matches", "statistics", "records?kind=label&key=discogs:1"):
        assert (await client.get(f"{API}/{path}")).status_code == 401
    assert world.browse.calls == []
