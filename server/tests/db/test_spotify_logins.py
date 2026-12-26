"""Logins under way, and what is stored of a login."""

import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from tests.db.test_token_store import (
    token,
)
from uyecat.infra.spotify.errors import (
    SpotifyRenewalError,
)
from uyecat.infra.spotify.user_auth import (
    UserTokenProvider,
)
from uyecat_tests.helpers import make_api_settings
from uyemanager.domain.spotify_account import (
    PendingLogin,
)
from uyemanager.infra.db.engine import (
    create_session_factory,
)
from uyemanager.infra.db.spotify_logins import (
    SqlAlchemyPendingLogins,
)
from uyemanager.infra.db.token_store import (
    SqlAlchemyTokenStore,
)

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

NOW = datetime(2026, 1, 1, tzinfo=UTC)
LATER = NOW + timedelta(minutes=10)


def pending(state: str, expires_at: datetime = LATER) -> PendingLogin:
    return PendingLogin(state, "verifier", "me", "https://x.test/spotify/callback", expires_at)


async def test_a_pending_login_is_taken_once_by_its_user_alone(
    session_factory: async_sessionmaker[AsyncSession],  # noqa: ARG001 - empties the tables
    app_dsn: str,
) -> None:
    engine = create_async_engine(app_dsn)
    try:
        # Two processes with pools of their own, under the rights of the server.
        first = SqlAlchemyPendingLogins(create_session_factory(engine))
        second = SqlAlchemyPendingLogins(create_session_factory(engine))
        await first.add(pending("a"), now=NOW)

        assert await second.take("a", "someone else") is None
        taken = await asyncio.gather(first.take("a", "me"), second.take("a", "me"))

        assert sorted(found is None for found in taken) == [False, True]
        assert pending("a") in taken
    finally:
        await engine.dispose()


async def test_adding_drops_the_logins_that_ran_out(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    logins = SqlAlchemyPendingLogins(session_factory)
    await logins.add(pending("old", NOW), now=NOW - timedelta(minutes=1))

    await logins.add(pending("new"), now=NOW)

    assert await logins.take("old", "me") is None
    assert await logins.take("new", "me") is not None


async def test_the_account_says_nothing_of_the_tokens_and_keeps_through_a_renewal(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    store = SqlAlchemyTokenStore(session_factory)
    await store.save(token())
    await store.set_display_name("client", "Listener")

    async def change(_: object) -> object:
        return token(access_token="next", obtained_at=LATER)

    await store.renew("client", change)  # type: ignore[arg-type]
    account = await store.account("client")

    assert account is not None
    assert (account.display_name, account.authorized_at) == ("Listener", NOW)
    assert account.renewal_failed_at is None
    await store.save(token())
    fresh = await store.account("client")
    assert fresh is not None
    assert fresh.display_name is None


async def test_a_refused_renewal_is_noted_until_a_renewal_works(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    store = SqlAlchemyTokenStore(session_factory)
    await store.save(token(expires_at=NOW))
    settings = make_api_settings(client_id="client", max_retries=0)

    async with httpx.AsyncClient() as http:
        with respx.mock:
            route = respx.post(settings.token_url)
            route.respond(400, json={"error": "invalid_grant"})
            with pytest.raises(SpotifyRenewalError):
                await UserTokenProvider(http, settings, store).token()
            refused = await store.account("client")

            route.respond(json={"access_token": "next", "expires_in": 3600})
            await UserTokenProvider(http, settings, store).token()
            healed = await store.account("client")

    assert refused is not None
    assert refused.renewal_failed_at is not None
    assert healed is not None
    assert healed.renewal_failed_at is None
