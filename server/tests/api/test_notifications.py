"""Notifications over HTTP."""

import httpx

from tests.api.world import (
    API,
    World,
    build_app,
    serving,
)

URL = f"{API}/notifications"


async def test_a_test_message_waits_for_the_worker(client: httpx.AsyncClient, world: World) -> None:
    shown = (await client.get(URL)).json()
    assert shown == {
        "configured": True,
        "pending": 0,
        "last_sent_at": None,
        "error": None,
        "error_at": None,
    }

    sent = await client.post(f"{URL}/test")

    assert sent.status_code == 202
    assert sent.json()["pending"] == 1
    assert [queued.notice.kind for queued in world.database.state.notices.values()] == ["test"]


async def test_nothing_is_sent_without_a_service(world: World) -> None:
    world.notifications = False
    async with serving(build_app(world), world.realm.token()) as client:
        refused = await client.post(f"{URL}/test")
        shown = await client.get(URL)

    assert refused.status_code == 409
    assert shown.json()["configured"] is False
    assert not world.database.state.notices
