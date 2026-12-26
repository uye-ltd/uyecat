"""Requests about matches: suggestions, decisions and what they say of the next build."""

from datetime import UTC, datetime

import httpx

from tests.api.world import (
    API,
    World,
)
from uyemanager.domain.catalog import (
    CatalogKind,
    CatalogSource,
    Decision,
    MatchDecision,
    MatchMethod,
    PendingPair,
    SourceInfo,
    SourceKey,
    StoredDecision,
)

WHEN = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)
ONE, TWO = SourceKey(CatalogSource.discogs, "1"), SourceKey(CatalogSource.discogs, "2")
PAIR = {"kind": "artist", "first": "discogs:1", "second": "discogs:2"}


def known(world: World) -> None:
    world.decisions.known = {
        ONE: SourceInfo("Burial", fetched_at=WHEN),
        TWO: SourceInfo("Burial (2)"),
    }


async def test_suggestions_are_shown_with_both_sides(
    client: httpx.AsyncClient, world: World
) -> None:
    known(world)
    world.decisions.suggestions = [
        PendingPair(CatalogKind.artist, ONE, TWO, MatchMethod.name, 0.75)
    ]

    shown = (await client.get(f"{API}/matches?kind=artist")).json()

    assert shown["total"] == 1
    first = shown["items"][0]["first"]
    assert (first["key"], first["name"], first["fetched_at"]) == (
        "discogs:1",
        "Burial",
        "2026-01-02T03:04:00Z",
    )
    assert first["url"].endswith("/artist/1")


async def test_a_decision_is_made_listed_and_forgotten(
    client: httpx.AsyncClient, world: World
) -> None:
    known(world)
    decision = MatchDecision.of(CatalogKind.artist, ONE, TWO, Decision.reject)
    world.decisions.stored = [StoredDecision(decision, WHEN, applied=False)]

    made = await client.post(f"{API}/matches/decisions", json=PAIR | {"decision": "reject"})
    listed = (await client.get(f"{API}/matches/decisions")).json()
    forgotten = await client.delete(f"{API}/matches/decisions", params=PAIR)

    assert made.status_code == 200, made.text
    assert (made.json()["change"], made.json()["decision"]) == ("recorded", "reject")
    assert "due" in made.json()["build"]
    assert listed["items"][0]["applied"] is False
    assert forgotten.json()["change"] == "removed"


async def test_a_wrong_decision_is_refused(client: httpx.AsyncClient, world: World) -> None:
    known(world)
    url = f"{API}/matches/decisions"

    same = await client.post(url, json=PAIR | {"second": "discogs:1", "decision": "reject"})
    malformed = await client.post(url, json=PAIR | {"first": "nope", "decision": "reject"})
    unknown = await client.post(url, json=PAIR | {"second": "discogs:9", "decision": "confirm"})
    extra = await client.post(url, json=PAIR | {"decision": "confirm", "note": "x"})

    assert [same.status_code, malformed.status_code, extra.status_code] == [422, 422, 422]
    assert unknown.status_code == 404, unknown.text
