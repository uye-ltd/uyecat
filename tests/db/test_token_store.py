"""The OAuth token row, and the fact that a data reset keeps your login."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from spotify_scraper.infrastructure.db.token_store import SqlAlchemyTokenStore
from spotify_scraper.infrastructure.spotify.user_auth import UserToken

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
    assert len(await store.load_all()) == 1


async def test_scopes_survive_as_a_list(store: SqlAlchemyTokenStore) -> None:
    await store.save(token(scopes=("a", "b", "c")))

    loaded = await store.load("client")

    assert loaded is not None
    assert loaded.scopes == ("a", "b", "c")


async def test_logging_out_removes_the_row(store: SqlAlchemyTokenStore) -> None:
    await store.save(token())

    await store.delete("client")

    assert await store.load("client") is None
    assert await store.load_all() == []


async def test_deleting_an_unknown_client_is_harmless(
    store: SqlAlchemyTokenStore,
) -> None:
    await store.delete("nobody")

    assert await store.load_all() == []


async def test_load_all_sees_every_app(store: SqlAlchemyTokenStore) -> None:
    await store.save(token("first"))
    await store.save(token("second"))

    assert {t.client_id for t in await store.load_all()} == {"first", "second"}


async def test_a_login_can_be_carried_across_a_reset(
    store: SqlAlchemyTokenStore,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """What `db reset` does: read the logins out, rebuild, put them back."""
    await store.save(token())
    carried = await store.load_all()

    async with session_factory() as session:
        # Stand in for the downgrade/upgrade cycle.
        await session.execute(text("TRUNCATE oauth_tokens"))
        await session.commit()
    assert await store.load_all() == []

    for saved in carried:
        await store.save(saved)

    restored = await store.load("client")
    assert restored is not None
    assert restored.refresh_token == "refresh"
