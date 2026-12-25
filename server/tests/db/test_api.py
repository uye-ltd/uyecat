"""The API over a real database, under the role it has on the server.

That role reads and writes rows: it can neither change nor truncate a table.
"""

import asyncio
from collections.abc import AsyncIterator

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.api.world import (
    API,
    api_settings,
    serving,
)
from uyemanager.api.main import (
    create_app,
)
from uyemanager.core.settings import (
    DbSettings,
    Settings,
)

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

# Nothing listens there.
NOWHERE = "postgresql+asyncpg://nobody:nothing@127.0.0.1:1/nowhere"


def settings_for(dsn: str, migration_url: str | None = None) -> Settings:
    database = DbSettings(
        _env_file=None,  # type: ignore[call-arg]
        url=dsn,
        migration_url=SecretStr(migration_url) if migration_url else None,
        # Fewer connections than requests at once.
        pool_size=2,
        max_overflow=1,
    )
    return api_settings(environment="development", dev_user="demo").model_copy(
        update={"db": database}
    )


@pytest.fixture
async def client(
    session_factory: async_sessionmaker[AsyncSession],  # noqa: ARG001 - empties the tables
    app_dsn: str,
    migrated_database: str,
) -> AsyncIterator[httpx.AsyncClient]:
    application = create_app(settings_for(app_dsn, migrated_database))
    async with serving(application) as client:
        await client.get("/auth/login")
        yield client


def job(number: int) -> dict[str, object]:
    return {
        "goal": "artist_releases",
        "sources": ["discogs"],
        "query": str(number),
        "subjects": {"discogs": {"key": str(number), "name": f"Artist {number}"}},
    }


async def test_requests_at_once_share_the_pool(client: httpx.AsyncClient) -> None:
    made = await asyncio.gather(*(client.post(f"{API}/jobs", json=job(n)) for n in range(1, 13)))
    ids = [response.json()["id"] for response in made]

    answers = await asyncio.gather(
        *(client.get(f"{API}/overview") for _ in range(10)),
        *(client.post(f"{API}/jobs/{i}/move", json={"before": ids[0]}) for i in ids[1:6]),
        *(client.post(f"{API}/jobs/{i}/pause") for i in ids[6:]),
        client.patch(f"{API}/settings", json={"slice_requests": 10}),
        client.post(f"{API}/catalog/build"),
    )

    assert {response.status_code for response in made} == {201}
    assert {response.status_code for response in answers} == {200, 202}
    queue = (await client.get(f"{API}/jobs")).json()
    assert (queue["total"], len({item["id"] for item in queue["items"]})) == (12, 12)
    events = (await client.get(f"{API}/jobs/{ids[0]}/events")).json()["items"]
    assert events[0]["kind"] == "created"


async def test_every_read_and_change_works_without_more_rights(
    client: httpx.AsyncClient,
) -> None:
    made = (await client.post(f"{API}/jobs", json=job(1) | {"repeat": "day"})).json()
    one = f"{API}/jobs/{made['id']}"

    for method, path, body in (
        ("POST", f"{one}/cancel", None),
        ("POST", f"{one}/run-again", None),
        ("PUT", f"{one}/repeat", {"repeat": None}),
        ("GET", f"{API}/jobs/finished", None),
        ("GET", f"{API}/jobs/repeats", None),
        ("GET", f"{API}/sources", None),
        ("GET", f"{API}/catalog/build", None),
        ("GET", f"{API}/settings", None),
        ("GET", f"{API}/overview", None),
        ("GET", "/ready", None),
    ):
        response = await client.request(method, path, json=body)

        assert response.status_code < 300, (path, response.text)


async def test_a_database_that_is_away_is_reported() -> None:
    async with serving(create_app(settings_for(NOWHERE))) as client:
        await client.get("/auth/login")
        live = await client.get("/live")
        ready = await client.get("/ready")
        overview = await client.get(f"{API}/overview")

    assert (live.status_code, ready.status_code) == (200, 503)
    assert (overview.status_code, overview.json()["code"]) == (503, "database_unavailable")
