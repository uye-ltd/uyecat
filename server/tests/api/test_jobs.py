"""Requests about jobs: what goes in, what comes out, and which status an error gets."""

from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

import httpx

from tests.api.world import (
    API,
    NOW,
    SPOTIFY_ARTIST,
    World,
)
from tests.jobs.fakes import (
    DISCOGS,
    SPOTIFY,
)
from uyecat.domain.errors import (
    CatalogUnavailableError,
    NotAuthorizedError,
    QuotaExhaustedError,
)
from uyemanager.jobs.transitions import (
    Outcome,
    Result,
)

SPEC: dict[str, Any] = {
    "goal": "artist_releases",
    "sources": ["spotify", "discogs"],
    "query": "Burial",
    "subjects": {
        "spotify": {"key": SPOTIFY_ARTIST, "name": "Burial"},
        "discogs": {"key": "42", "name": "Burial"},
    },
    "options": {"spotify": {"include_groups": ["album"], "full_tracks": False}},
}


async def make(client: httpx.AsyncClient, **changes: Any) -> dict[str, Any]:  # noqa: ANN401
    response = await client.post(f"{API}/jobs", json=SPEC | changes)
    assert response.status_code == 201, response.text
    job: dict[str, Any] = response.json()
    return job


async def test_the_goals_describe_the_form(client: httpx.AsyncClient) -> None:
    goals = (await client.get(f"{API}/goals")).json()["items"]

    artist = goals[0]
    assert (artist["goal"], artist["subject"], artist["depths"]) == (
        "artist_releases",
        "artist",
        [],
    )
    spotify = artist["sources"][0]
    assert spotify["source"] == "spotify"
    assert spotify["options"][0]["default"] == ["album", "single", "compilation"]


async def test_a_job_is_previewed_and_queued(client: httpx.AsyncClient, world: World) -> None:
    found = await client.post(
        f"{API}/preview/candidates",
        json={"goal": "artist_releases", "sources": ["spotify", "discogs"], "query": "Burial"},
    )
    cost = await client.post(f"{API}/preview/cost", json=SPEC)
    job = await make(client, repeat="week", estimated_requests={"spotify": 500})

    spotify = found.json()["items"][0]
    assert (spotify["source"], spotify["problem"]) == ("spotify", None)
    assert spotify["found"][0] == {
        "key": SPOTIFY_ARTIST,
        "name": "Burial",
        "url": "https://example.test",
        "detail": "a detail",
        "image_url": "",
        "followers": None,
        "genres": [],
    }
    assert cost.json()["items"][1] == {
        "source": "discogs",
        "requests": 10,
        "at_least": False,
        "seconds": 10.0,
        "problem": None,
        "hidden": False,
    }
    assert job["state"] == "queued"
    assert (job["repeat"], job["created_at"]) == ("week", "2026-03-01T12:30:00Z")
    assert job["options"]["spotify"]["include_groups"] == ["album"]
    assert [(s["source"], s["large"], s["estimated_requests"]) for s in job["steps"]] == [
        ("spotify", True, 500),
        ("discogs", False, None),
    ]
    assert sum(world.database.state.usage.values()) == 4


async def test_a_preview_says_why_a_source_cannot_answer(
    client: httpx.AsyncClient, world: World
) -> None:
    until = NOW + timedelta(hours=3)
    world.sources[SPOTIFY].failure = QuotaExhaustedError("too many", resets_at=until)
    world.sources[DISCOGS].failure = NotAuthorizedError("set a token")

    spotify, discogs = (await client.post(f"{API}/preview/cost", json=SPEC)).json()["items"]

    assert spotify["problem"] == {
        "kind": "quota",
        "message": "too many",
        "retry_at": "2026-03-01T15:30:00Z",
    }
    assert discogs["problem"]["kind"] == "login"


async def test_a_preview_says_that_the_subject_is_hidden(
    client: httpx.AsyncClient, world: World
) -> None:
    world.database.state.hidden.add((SPOTIFY, SPOTIFY_ARTIST))

    spotify, discogs = (await client.post(f"{API}/preview/cost", json=SPEC)).json()["items"]

    assert (spotify["hidden"], discogs["hidden"]) == (True, False)
    assert (await client.post(f"{API}/jobs", json=SPEC)).status_code == 201


async def test_the_life_of_a_job(client: httpx.AsyncClient, world: World) -> None:
    first = await make(client)
    world.clock.pass_(minutes=1)
    second = await make(client, sources=["discogs"], options={})
    one = f"{API}/jobs/{first['id']}"

    moved = await client.post(f"{API}/jobs/{second['id']}/move", json={"before": first["id"]})
    paused = await client.post(f"{one}/pause")
    continued = await client.post(f"{one}/continue")
    repeated = await client.put(f"{one}/repeat", json={"repeat": "day"})
    listed = await client.get(f"{API}/jobs/repeats")
    cancelled = await client.post(f"{one}/cancel")
    again = await client.post(f"{one}/run-again")
    queue = await client.get(f"{API}/jobs", params={"limit": 1, "offset": 1})
    finished = await client.get(f"{API}/jobs/finished")
    events = (await client.get(f"{one}/events", params={"limit": 2})).json()["items"]
    later = await client.get(f"{one}/events", params={"after": events[-1]["id"]})

    assert [job["id"] for job in moved.json()["items"]] == [second["id"], first["id"]]
    assert (paused.json()["state"], continued.json()["state"]) == ("paused", "queued")
    assert repeated.json()["repeat"] == "day"
    assert [job["id"] for job in listed.json()["items"]] == [first["id"]]
    assert cancelled.json()["state"] == "cancelled"
    assert again.status_code == 201
    assert again.json()["id"] not in {first["id"], second["id"]}
    assert (len(queue.json()["items"]), queue.json()["total"]) == (1, 2)
    assert [job["id"] for job in finished.json()["items"]] == [first["id"]]
    assert [event["kind"] for event in events] == ["created", "paused"]
    assert later.json()["items"][0]["kind"] == "continued"
    assert (await client.get(one)).json()["finished_at"] == "2026-03-01T12:31:00Z"
    assert (await client.post(f"{one}/pause")).status_code == 409
    assert (await client.post(f"{one}/move", json={"before": None})).status_code == 409


async def test_an_unknown_job_is_not_found(client: httpx.AsyncClient) -> None:
    unknown = f"{API}/jobs/{uuid4()}"
    for method, path in (("GET", ""), ("GET", "/events"), ("POST", "/pause"), ("POST", "/cancel")):
        response = await client.request(method, unknown + path)

        assert (response.status_code, response.json()["code"]) == (404, "not_found")
        assert response.json()["instance"].endswith(path)


async def test_a_request_that_makes_no_sense_is_refused(client: httpx.AsyncClient) -> None:
    refused = [
        SPEC | {"sources": []},
        SPEC | {"sources": ["catalog"]},
        SPEC | {"subjects": {}},
        SPEC | {"options": {"spotify": {"full_tracks": "yes"}}},
        SPEC | {"goal": "everything"},
        SPEC | {"query": "a\u0000b"},
        SPEC | {"surprise": 1},
    ]
    for body in refused:
        response = await client.post(f"{API}/jobs", json=body)

        assert (response.status_code, response.json()["code"]) == (422, "invalid"), body


async def test_settings_are_read_and_changed(client: httpx.AsyncClient) -> None:
    before = (await client.get(f"{API}/settings")).json()
    after = await client.patch(
        f"{API}/settings", json={"spotify_daily_ceiling": None, "slice_requests": 50}
    )
    wrong = await client.patch(f"{API}/settings", json={"slice_requests": None})
    unknown = await client.patch(f"{API}/settings", json={"speed": 9})

    assert before["spotify_daily_ceiling"] == 3000
    assert after.json() == before | {"spotify_daily_ceiling": None, "slice_requests": 50}
    assert (wrong.status_code, unknown.status_code) == (422, 422)
    assert "slice_requests" in wrong.json()["detail"]


async def test_a_build_is_asked_for(client: httpx.AsyncClient) -> None:
    before = (await client.get(f"{API}/catalog/build")).json()
    asked = await client.post(f"{API}/catalog/build")

    assert (before["due"], before["reasons"], before["requested_at"]) == (True, ["first"], None)
    assert asked.status_code == 202
    assert datetime.fromisoformat(asked.json()["requested_at"]) == NOW


async def test_the_overview_holds_what_is_polled(client: httpx.AsyncClient, world: World) -> None:
    quiet = (await client.get(f"{API}/overview")).json()
    job = await make(client, sources=["discogs"], options={})
    queue = world.queue()
    lease = await queue.claim(DISCOGS)
    assert lease
    busy = (await client.get(f"{API}/overview")).json()
    await queue.settle(lease, Outcome(Result.failed, "no token"), done=0, total=None, requests=3)
    failed = (await client.get(f"{API}/overview")).json()
    sources = (await client.get(f"{API}/sources")).json()["items"]

    assert (quiet["poll_after_seconds"], quiet["jobs"], quiet["attention"]) == (30, [], [])
    assert busy["poll_after_seconds"] == 2
    assert busy["counts"] == {"total": 1, "running": 1, "queued": 0, "waiting": 0, "paused": 0}
    assert (busy["jobs"][0]["id"], busy["jobs"][0]["name"]) == (job["id"], "Burial")
    assert busy["jobs"][0]["depth"] is None
    assert busy["jobs"][0]["steps"][0]["stop_request"] is None
    assert busy["sources"][1]["running"]["job_id"] == job["id"]
    assert failed["attention"] == [
        {
            "kind": "failed_job",
            "message": "no token",
            "error_kind": "login",
            "source": "discogs",
            "job_id": job["id"],
            "goal": "artist_releases",
            "name": "Burial",
        }
    ]
    spotify, discogs, _ = sources
    assert spotify["login"] == {"logged_in": True, "missing_scopes": [], "renewal_failed": False}
    assert (discogs["requests_24h"], discogs["login"], discogs["running"]) == (3, None, None)


async def test_a_source_that_is_away_answers_503(client: httpx.AsyncClient, world: World) -> None:
    assert world.context
    until = NOW + timedelta(hours=3)
    errors = {
        QuotaExhaustedError("spent", resets_at=until): (503, "source_quota"),
        NotAuthorizedError("not logged in"): (409, "source_not_authorized"),
        CatalogUnavailableError("down"): (503, "source_unavailable"),
    }
    for error, expected in errors.items():

        async def fail(*_: object, error: Exception = error) -> None:
            raise error

        world.context.manage.settings = fail  # type: ignore[method-assign,assignment]
        response = await client.get(f"{API}/settings")

        problem = response.json()
        assert (response.status_code, problem["code"]) == expected
        if isinstance(error, QuotaExhaustedError):
            assert problem["retry_at"] == "2026-03-01T15:30:00Z"
            assert int(response.headers["retry-after"]) >= 0
            assert problem["type"] == "urn:uyecat:problem:source-quota"
