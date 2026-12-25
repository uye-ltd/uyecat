"""The PKCE token provider: exchange, refresh, rotation and scope enforcement."""

import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx

from uyecat.infra.spotify.errors import (
    SpotifyAuthError,
)
from uyecat.infra.spotify.pkce import (
    generate_challenge,
)
from uyecat.infra.spotify.user_auth import (
    UserToken,
    UserTokenProvider,
)
from uyecat.settings import (
    ApiSettings,
)
from uyecat_tests.fakes import (
    FakeTokenStore,
)
from uyecat_tests.helpers import (
    make_api_settings,
)

TOKEN_URL = "https://accounts.spotify.com/api/token"
REDIRECT = "http://127.0.0.1:8888/callback"
NOW = datetime(2026, 1, 1, tzinfo=UTC)


class FakeClock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def store() -> FakeTokenStore:
    return FakeTokenStore()


@pytest.fixture
def settings() -> ApiSettings:
    return make_api_settings(client_id="client", max_retries=2, backoff_base=0.001)


def stored(**overrides: object) -> UserToken:
    defaults: dict[str, object] = {
        "client_id": "client",
        "access_token": "old-access",
        "refresh_token": "old-refresh",
        "expires_at": NOW + timedelta(hours=1),
        "scopes": ("user-library-read",),
        "obtained_at": NOW,
    }
    return UserToken(**(defaults | overrides))  # type: ignore[arg-type]


def token_response(**overrides: object) -> httpx.Response:
    body: dict[str, object] = {
        "access_token": "new-access",
        "refresh_token": "new-refresh",
        "expires_in": 3600,
        "scope": "user-library-read",
    }
    return httpx.Response(200, json=body | overrides)


def provider(
    http: httpx.AsyncClient,
    settings: ApiSettings,
    store: FakeTokenStore,
    clock: FakeClock,
    scopes: tuple[str, ...] = (),
) -> UserTokenProvider:
    return UserTokenProvider(http, settings, store, required_scopes=scopes, now=clock)


# --- exchanging the authorization code -------------------------------------


@respx.mock
async def test_the_code_exchange_sends_the_verifier_and_no_secret(
    http: httpx.AsyncClient, settings: ApiSettings, store: FakeTokenStore, clock: FakeClock
) -> None:
    route = respx.post(TOKEN_URL).mock(return_value=token_response())
    challenge = generate_challenge()

    token = await provider(http, settings, store, clock).exchange_code(
        "the-code", challenge, REDIRECT
    )

    body = route.calls.last.request.content.decode()
    assert "grant_type=authorization_code" in body
    assert f"code_verifier={challenge.verifier}" in body
    assert "client_secret" not in body
    assert token.access_token == "new-access"


@respx.mock
async def test_the_exchanged_token_is_stored(
    http: httpx.AsyncClient, settings: ApiSettings, store: FakeTokenStore, clock: FakeClock
) -> None:
    respx.post(TOKEN_URL).mock(return_value=token_response())

    await provider(http, settings, store, clock).exchange_code(
        "code", generate_challenge(), REDIRECT
    )

    assert (await store.load("client")) is not None


@respx.mock
async def test_granted_scopes_are_recorded(
    http: httpx.AsyncClient, settings: ApiSettings, store: FakeTokenStore, clock: FakeClock
) -> None:
    respx.post(TOKEN_URL).mock(
        return_value=token_response(scope="user-follow-read user-library-read")
    )

    token = await provider(http, settings, store, clock).exchange_code(
        "code", generate_challenge(), REDIRECT
    )

    assert token.scopes == ("user-follow-read", "user-library-read")


@respx.mock
async def test_an_exchange_without_a_refresh_token_is_refused(
    http: httpx.AsyncClient, settings: ApiSettings, store: FakeTokenStore, clock: FakeClock
) -> None:
    respx.post(TOKEN_URL).mock(
        return_value=httpx.Response(200, json={"access_token": "a", "expires_in": 3600})
    )

    with pytest.raises(SpotifyAuthError, match="no refresh_token"):
        await provider(http, settings, store, clock).exchange_code(
            "code", generate_challenge(), REDIRECT
        )


@respx.mock
async def test_a_rejected_exchange_reports_the_body(
    http: httpx.AsyncClient, settings: ApiSettings, store: FakeTokenStore, clock: FakeClock
) -> None:
    respx.post(TOKEN_URL).mock(return_value=httpx.Response(400, json={"error": "invalid_grant"}))

    with pytest.raises(SpotifyAuthError, match="invalid_grant"):
        await provider(http, settings, store, clock).exchange_code(
            "code", generate_challenge(), REDIRECT
        )


# --- serving and refreshing ------------------------------------------------


async def test_no_stored_login_names_the_command_to_run(
    http: httpx.AsyncClient, settings: ApiSettings, store: FakeTokenStore, clock: FakeClock
) -> None:
    with pytest.raises(SpotifyAuthError, match="auth login --scope user-follow-read"):
        await provider(http, settings, store, clock, ("user-follow-read",)).token()


async def test_a_valid_token_is_served_without_a_request(
    http: httpx.AsyncClient, settings: ApiSettings, store: FakeTokenStore, clock: FakeClock
) -> None:
    await store.save(stored())

    assert await provider(http, settings, store, clock).token() == "old-access"


async def test_a_login_with_more_scopes_counts_without_a_restart(
    http: httpx.AsyncClient, settings: ApiSettings, store: FakeTokenStore, clock: FakeClock
) -> None:
    await store.save(stored(scopes=()))
    auth = provider(http, settings, store, clock, ("user-library-read",))
    with pytest.raises(SpotifyAuthError, match="missing scope"):
        await auth.token()

    await store.save(stored(access_token="again"))

    assert await auth.token() == "again"


@respx.mock
async def test_an_expired_token_is_refreshed(
    http: httpx.AsyncClient, settings: ApiSettings, store: FakeTokenStore, clock: FakeClock
) -> None:
    await store.save(stored())
    route = respx.post(TOKEN_URL).mock(return_value=token_response())
    clock.now = NOW + timedelta(hours=2)

    assert await provider(http, settings, store, clock).token() == "new-access"
    assert "grant_type=refresh_token" in route.calls.last.request.content.decode()


@respx.mock
async def test_a_refused_token_is_replaced_before_it_expires(
    http: httpx.AsyncClient, settings: ApiSettings, store: FakeTokenStore, clock: FakeClock
) -> None:
    await store.save(stored())
    respx.post(TOKEN_URL).mock(return_value=token_response())

    assert await provider(http, settings, store, clock).token(refused="old-access") == "new-access"


@respx.mock
async def test_a_refusal_of_a_token_already_replaced_renews_nothing(
    http: httpx.AsyncClient, settings: ApiSettings, store: FakeTokenStore, clock: FakeClock
) -> None:
    await store.save(stored())
    route = respx.post(TOKEN_URL).mock(return_value=token_response())
    auth = provider(http, settings, store, clock)

    answers = await asyncio.gather(*(auth.token(refused="old-access") for _ in range(5)))

    assert answers == ["new-access"] * 5
    assert route.call_count == 1


@respx.mock
async def test_a_rotated_refresh_token_is_kept(
    http: httpx.AsyncClient, settings: ApiSettings, store: FakeTokenStore, clock: FakeClock
) -> None:
    await store.save(stored())
    respx.post(TOKEN_URL).mock(return_value=token_response(refresh_token="rotated"))

    await provider(http, settings, store, clock).token(refused="old-access")

    saved = await store.load("client")
    assert saved is not None
    assert saved.refresh_token == "rotated"


@respx.mock
async def test_an_unrotated_refresh_token_survives(
    http: httpx.AsyncClient, settings: ApiSettings, store: FakeTokenStore, clock: FakeClock
) -> None:
    await store.save(stored())
    body = {"access_token": "new-access", "expires_in": 3600, "scope": "user-library-read"}
    respx.post(TOKEN_URL).mock(return_value=httpx.Response(200, json=body))

    await provider(http, settings, store, clock).token(refused="old-access")

    saved = await store.load("client")
    assert saved is not None
    assert saved.refresh_token == "old-refresh"


@respx.mock
async def test_a_failed_refresh_surfaces_clearly(
    http: httpx.AsyncClient, settings: ApiSettings, store: FakeTokenStore, clock: FakeClock
) -> None:
    await store.save(stored())
    respx.post(TOKEN_URL).mock(side_effect=httpx.ConnectError("offline"))

    with pytest.raises(SpotifyAuthError, match="token request failed"):
        await provider(http, settings, store, clock).token(refused="old-access")


# --- scopes ----------------------------------------------------------------


async def test_a_missing_scope_is_caught_before_any_request(
    http: httpx.AsyncClient, settings: ApiSettings, store: FakeTokenStore, clock: FakeClock
) -> None:
    await store.save(stored(scopes=("user-library-read",)))

    with pytest.raises(SpotifyAuthError) as excinfo:
        await provider(http, settings, store, clock, ("playlist-read-private",)).token()

    assert "playlist-read-private" in str(excinfo.value)
    assert "auth login --scope playlist-read-private" in str(excinfo.value)


async def test_granted_scopes_pass_the_check(
    http: httpx.AsyncClient, settings: ApiSettings, store: FakeTokenStore, clock: FakeClock
) -> None:
    await store.save(stored(scopes=("user-follow-read", "user-library-read")))

    assert (
        await provider(http, settings, store, clock, ("user-library-read",)).token() == "old-access"
    )


def test_a_token_reports_only_the_scopes_it_lacks() -> None:
    token = stored(scopes=("a", "b"))

    assert token.missing(["a", "c"]) == ("c",)
    assert token.missing(["a", "b"]) == ()


def test_expiry_leaves_a_margin() -> None:
    token = stored(expires_at=NOW + timedelta(seconds=10))

    assert token.is_expired(NOW) is True
    assert stored(expires_at=NOW + timedelta(hours=1)).is_expired(NOW) is False


@respx.mock
async def test_a_renewal_survives_a_passing_failure(
    http: httpx.AsyncClient, settings: ApiSettings, store: FakeTokenStore, clock: FakeClock
) -> None:
    store.tokens["client"] = stored(expires_at=NOW)
    respx.post(TOKEN_URL).mock(side_effect=[httpx.ReadTimeout("blip"), token_response()])
    provider = UserTokenProvider(http, settings, store, now=clock)

    assert await provider.token() == "new-access"


@respx.mock
async def test_a_cancelled_renewal_is_still_saved(
    http: httpx.AsyncClient, settings: ApiSettings, store: FakeTokenStore, clock: FakeClock
) -> None:
    """Spotify has rotated the refresh token by then, so dropping the answer loses the login."""
    await store.save(stored())
    auth = provider(http, settings, store, clock)
    asked, answer = asyncio.Event(), asyncio.Event()

    async def slow(_: httpx.Request) -> httpx.Response:
        asked.set()
        await answer.wait()
        return token_response()

    route = respx.post(TOKEN_URL).mock(side_effect=slow)
    renewing = asyncio.create_task(auth.token(refused="old-access"))
    await asked.wait()
    renewing.cancel()
    waiting = asyncio.create_task(auth.token(refused="old-access"))
    await asyncio.sleep(0)
    renewing.cancel()
    await asyncio.sleep(0)
    assert not renewing.done()
    answer.set()

    with pytest.raises(asyncio.CancelledError):
        await renewing
    assert store.tokens["client"].refresh_token == "new-refresh"
    assert await waiting == "new-access"
    assert route.call_count == 1


# --- another process sharing the store --------------------------------------


def rotated(**overrides: object) -> UserToken:
    """Build what a second process leaves behind after it refreshed."""
    defaults: dict[str, object] = {
        "access_token": "their-access",
        "refresh_token": "their-refresh",
        "expires_at": NOW + timedelta(hours=3),
        "obtained_at": NOW + timedelta(hours=2),
    }
    return stored(**(defaults | overrides))


@pytest.mark.parametrize("refused", [None, "old-access"])
@respx.mock
async def test_a_newer_stored_token_is_used_instead_of_refreshing(
    http: httpx.AsyncClient,
    settings: ApiSettings,
    store: FakeTokenStore,
    clock: FakeClock,
    refused: str | None,
) -> None:
    await store.save(stored())
    auth = provider(http, settings, store, clock)
    await auth.token()
    await store.save(rotated())
    if refused is None:
        clock.now = NOW + timedelta(hours=2)
    route = respx.post(TOKEN_URL).mock(return_value=token_response())

    assert await auth.token(refused=refused) == "their-access"
    assert not route.called


@respx.mock
async def test_a_newer_but_expired_stored_token_is_refreshed_from(
    http: httpx.AsyncClient, settings: ApiSettings, store: FakeTokenStore, clock: FakeClock
) -> None:
    await store.save(stored())
    auth = provider(http, settings, store, clock)
    await auth.token()
    await store.save(rotated())
    clock.now = NOW + timedelta(hours=4)
    route = respx.post(TOKEN_URL).mock(return_value=token_response())

    assert await auth.token() == "new-access"
    assert "their-refresh" in route.calls.last.request.content.decode()


@respx.mock
async def test_two_processes_spend_one_refresh_token_once(
    http: httpx.AsyncClient, settings: ApiSettings, store: FakeTokenStore, clock: FakeClock
) -> None:
    await store.save(stored())
    route = respx.post(TOKEN_URL).mock(return_value=token_response())
    first, second = (provider(http, settings, store, clock) for _ in range(2))

    answers = await asyncio.gather(
        first.token(refused="old-access"), second.token(refused="old-access")
    )

    assert set(answers) == {"new-access"}
    assert route.call_count == 1


@respx.mock
async def test_a_login_removed_meanwhile_is_not_brought_back(
    http: httpx.AsyncClient, settings: ApiSettings, store: FakeTokenStore, clock: FakeClock
) -> None:
    await store.save(stored())
    auth = provider(http, settings, store, clock)
    await auth.token()
    await store.delete("client")
    clock.now = NOW + timedelta(hours=2)

    with pytest.raises(SpotifyAuthError, match="not logged in"):
        await auth.token()
    assert not store.tokens


@respx.mock
async def test_a_revoked_login_still_fails(
    http: httpx.AsyncClient, settings: ApiSettings, store: FakeTokenStore, clock: FakeClock
) -> None:
    await store.save(stored())
    route = respx.post(TOKEN_URL).mock(
        return_value=httpx.Response(400, json={"error": "invalid_grant"})
    )

    with pytest.raises(SpotifyAuthError, match="invalid_grant"):
        await provider(http, settings, store, clock).token(refused="old-access")
    assert route.call_count == 1
