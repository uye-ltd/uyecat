"""The OAuth token row."""

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from uyecat.infra.spotify.user_auth import (
    UserToken,
    UserTokenProvider,
)
from uyecat_tests.helpers import make_api_settings
from uyemanager.infra.db.engine import (
    create_session_factory,
)
from uyemanager.infra.db.token_store import (
    SqlAlchemyTokenStore,
)
from uyemanager.infra.spotify_player import (
    SpotifyPlayerTokens,
)

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

NOW = datetime(2026, 1, 1, tzinfo=UTC)


@pytest.fixture
def store(session_factory: async_sessionmaker[AsyncSession]) -> SqlAlchemyTokenStore:
    return SqlAlchemyTokenStore(session_factory)


def token(client_id: str = "client", **overrides: object) -> UserToken:
    defaults: dict[str, object] = {
        "client_id": client_id,
        "access_token": "access",
        "refresh_token": "refresh",
        "expires_at": NOW + timedelta(hours=1),
        "scopes": ("user-library-read",),
        "obtained_at": NOW,
    }
    return UserToken(**(defaults | overrides))  # type: ignore[arg-type]


async def test_a_token_round_trips(store: SqlAlchemyTokenStore) -> None:
    await store.save(token())

    loaded = await store.load("client")

    assert loaded is not None
    assert loaded.access_token == "access"
    assert loaded.refresh_token == "refresh"
    assert loaded.scopes == ("user-library-read",)
    assert loaded.expires_at == NOW + timedelta(hours=1)


async def test_an_unknown_client_reads_as_none(store: SqlAlchemyTokenStore) -> None:
    assert await store.load("nobody") is None


async def test_saving_again_replaces_the_row(store: SqlAlchemyTokenStore) -> None:
    await store.save(token())
    await store.save(token(access_token="fresher", scopes=("user-follow-read",)))

    loaded = await store.load("client")

    assert loaded is not None
    assert loaded.access_token == "fresher"
    assert loaded.scopes == ("user-follow-read",)


async def test_scopes_survive_as_a_list(store: SqlAlchemyTokenStore) -> None:
    await store.save(token(scopes=("a", "b", "c")))

    loaded = await store.load("client")

    assert loaded is not None
    assert loaded.scopes == ("a", "b", "c")


async def test_logging_out_removes_the_row(store: SqlAlchemyTokenStore) -> None:
    await store.save(token())

    await store.delete("client")

    assert await store.load("client") is None


async def test_deleting_an_unknown_client_is_harmless(
    store: SqlAlchemyTokenStore,
) -> None:
    await store.delete("nobody")

    assert await store.load("nobody") is None


# -- Two processes that find the same token expired ------------------------------------------------


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient() as client:
        yield client


@respx.mock
async def test_two_processes_spend_one_refresh_token_once(
    migrated_database: str, store: SqlAlchemyTokenStore, http: httpx.AsyncClient
) -> None:
    """Each has a connection of its own; the second waits and takes what the first has stored."""
    settings = make_api_settings()
    await store.save(token(settings.client_id))
    asked, answer = asyncio.Event(), asyncio.Event()

    async def rotate(_: httpx.Request) -> httpx.Response:
        asked.set()
        await answer.wait()
        body = {"access_token": "second", "refresh_token": "rotated", "expires_in": 3600}
        return httpx.Response(200, json=body)

    route = respx.post(settings.token_url).mock(side_effect=rotate)
    engines = [create_async_engine(migrated_database) for _ in range(2)]
    try:
        first, second = (
            asyncio.create_task(
                UserTokenProvider(
                    http, settings, SqlAlchemyTokenStore(create_session_factory(engine))
                ).token()
            )
            for engine in engines
        )
        await asked.wait()
        await asyncio.sleep(0.2)
        assert not first.done()
        assert not second.done()
        # Reading is not blocked, so nobody whose token still works has to wait.
        assert (await store.load(settings.client_id)) == token(settings.client_id)
        answer.set()

        assert set(await asyncio.gather(first, second)) == {"second"}
    finally:
        for engine in engines:
            await engine.dispose()

    assert route.call_count == 1
    saved = await store.load(settings.client_id)
    assert saved is not None
    assert saved.refresh_token == "rotated"


async def test_a_renewal_that_fails_stores_nothing_and_lets_go(
    store: SqlAlchemyTokenStore,
) -> None:
    await store.save(token())

    async def refused(_: UserToken | None) -> UserToken:
        raise ValueError("no")

    async def renewed(stored: UserToken | None) -> UserToken:
        assert stored == token()
        return token(access_token="fresh")

    with pytest.raises(ValueError, match="no"):
        await store.renew("client", refused)

    assert await store.renew("client", renewed) == token(access_token="fresh")
    assert await store.load("client") == token(access_token="fresh")


@respx.mock
async def test_two_players_asking_at_once_renew_once(
    store: SqlAlchemyTokenStore, http: httpx.AsyncClient
) -> None:
    settings = make_api_settings(client_id="client")
    await store.save(token(settings.client_id, scopes=("streaming",)))

    async def rotate(_: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.2)
        body = {"access_token": "second", "refresh_token": "rotated", "expires_in": 3600}
        return httpx.Response(200, json=body)

    route = respx.post(settings.token_url).mock(side_effect=rotate)
    player = SpotifyPlayerTokens(http, settings, store, scopes=("streaming",))

    given = await asyncio.gather(player.issue(), player.issue())

    assert {issued.access_token for issued in given} == {"second"}
    assert route.call_count == 1
