"""The login to Spotify from the web client, with the accounts service answering as told."""

import asyncio
import logging
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import respx

from tests.api.spotify_fakes import (
    REDIRECT_URI,
)
from tests.api.world import (
    API,
    World,
    build_app,
    serving,
)
from uyecat.infra.spotify.user_auth import (
    UserToken,
)
from uyemanager.core.container import (
    PLAYER_SCOPES,
)

PLAYER = f"{API}/spotify/player-token"
LOGIN = f"{API}/spotify/login"
CALLBACK = f"{API}/spotify/callback"
TOKEN_URL = "https://accounts.spotify.com/api/token"
CODE = "secret-code-from-spotify"
ACCESS = "secret-access-token"
REFRESH = "secret-refresh-token"


@pytest.fixture
def accounts() -> Iterator[respx.MockRouter]:
    with respx.mock(assert_all_called=False) as router:
        router.route(host="localhost").pass_through()
        router.post(TOKEN_URL, name="token").respond(
            json={
                "access_token": ACCESS,
                "refresh_token": REFRESH,
                "expires_in": 3600,
                "scope": "user-follow-read user-library-read",
            }
        )
        router.get("https://api.spotify.com/v1/me", name="me").respond(
            json={"id": "u", "display_name": "Listener", "email": "secret@example.test"}
        )
        yield router


async def start(client: httpx.AsyncClient) -> dict[str, str]:
    """Start a login and return the query of the address of Spotify."""
    response = await client.post(LOGIN)
    assert response.status_code == 200
    query = parse_qs(urlsplit(response.json()["authorize_url"]).query)
    return {name: values[0] for name, values in query.items()}


async def test_a_login_from_the_start_to_the_end(
    client: httpx.AsyncClient,
    world: World,
    accounts: respx.MockRouter,
    caplog: pytest.LogCaptureFixture,
) -> None:
    world.scopes = None
    caplog.set_level(logging.DEBUG)

    before = (await client.get(LOGIN)).json()
    query = await start(client)
    verifier = world.pending.logins[query["state"]].verifier
    finished = await client.post(CALLBACK, json={"state": query["state"], "code": CODE})
    after = await client.get(LOGIN)

    assert (before["logged_in"], before["redirect_uri"]) == (False, REDIRECT_URI)
    assert query["redirect_uri"] == REDIRECT_URI
    assert query["scope"] == (
        "streaming user-follow-read user-library-read user-modify-playback-state "
        "user-read-email user-read-private"
    )
    assert finished.status_code == 204
    sent = parse_qs(accounts["token"].calls.last.request.content.decode())
    assert (sent["code_verifier"], sent["redirect_uri"]) == ([verifier], [REDIRECT_URI])
    body = after.json()
    assert (body["logged_in"], body["display_name"], body["missing_scopes"]) == (
        True,
        "Listener",
        [],
    )
    said = after.text + finished.text + caplog.text
    for secret in (CODE, ACCESS, REFRESH, verifier, "secret@example.test"):
        assert secret not in said


async def test_a_state_serves_once(client: httpx.AsyncClient, accounts: respx.MockRouter) -> None:
    query = await start(client)
    sent = {"state": query["state"], "code": CODE}

    both = await asyncio.gather(client.post(CALLBACK, json=sent), client.post(CALLBACK, json=sent))

    assert sorted(response.status_code for response in both) == [204, 409]
    assert accounts["token"].call_count == 1
    again = await client.post(CALLBACK, json=sent)
    assert again.json()["code"] == "spotify_login_wrong_state"


async def test_a_login_of_another_user_cannot_be_finished(
    world: World, accounts: respx.MockRouter
) -> None:
    async with serving(build_app(world), world.realm.token()) as mine:
        query = await start(mine)
        other = {"Authorization": f"Bearer {world.realm.token(sub='subject-2')}"}

        theirs = await mine.post(
            CALLBACK, json={"state": query["state"], "code": CODE}, headers=other
        )

        assert theirs.json()["code"] == "spotify_login_wrong_state"
        assert not accounts["token"].called
        kept = await mine.post(CALLBACK, json={"state": query["state"], "code": CODE})
        assert kept.status_code == 204


async def test_a_login_runs_out(
    client: httpx.AsyncClient, world: World, accounts: respx.MockRouter
) -> None:
    query = await start(client)
    world.clock.pass_(minutes=timedelta(minutes=11).seconds // 60)

    response = await client.post(CALLBACK, json={"state": query["state"], "code": CODE})

    assert response.json()["code"] == "spotify_login_expired"
    assert not accounts["token"].called


@pytest.mark.parametrize(
    ("sent", "code", "words"),
    [
        ({"error": "access_denied"}, "spotify_login_denied", "did not allow"),
        ({"error": "server_error"}, "spotify_login_rejected", "server_error"),
        ({"error": "<script>"}, "spotify_login_rejected", "did not log you in."),
        ({}, "spotify_login_rejected", "did not log you in"),
    ],
)
async def test_what_spotify_sends_back_instead_of_a_code(
    client: httpx.AsyncClient,
    accounts: respx.MockRouter,
    sent: dict[str, str],
    code: str,
    words: str,
) -> None:
    query = await start(client)

    response = await client.post(CALLBACK, json={"state": query["state"], **sent})

    assert (response.status_code, response.json()["code"]) == (409, code)
    assert words in response.json()["detail"]
    assert not accounts["token"].called


@pytest.mark.parametrize(
    ("answer", "status", "code", "words"),
    [
        (
            httpx.Response(
                400,
                json={"error": "invalid_grant", "error_description": "Invalid redirect URI"},
            ),
            409,
            "spotify_login_redirect_uri",
            f"add exactly {REDIRECT_URI}",
        ),
        (
            httpx.Response(400, json={"error": "invalid_grant"}),
            409,
            "spotify_login_rejected",
            "invalid_grant",
        ),
        (httpx.ConnectError("down"), 503, "spotify_login_network", "could not be reached"),
    ],
)
async def test_an_exchange_that_fails_stores_nothing(
    client: httpx.AsyncClient,
    world: World,
    accounts: respx.MockRouter,
    answer: httpx.Response | Exception,
    status: int,
    code: str,
    words: str,
) -> None:
    if isinstance(answer, Exception):
        accounts["token"].side_effect = answer
    else:
        accounts["token"].return_value = answer
    query = await start(client)

    response = await client.post(CALLBACK, json={"state": query["state"], "code": CODE})

    assert (response.status_code, response.json()["code"]) == (status, code)
    assert words in response.json()["detail"]
    assert CODE not in response.text
    assert world.spotify.token is None


async def test_a_login_stands_without_a_name(
    client: httpx.AsyncClient, accounts: respx.MockRouter
) -> None:
    accounts["me"].respond(500)
    query = await start(client)

    await client.post(CALLBACK, json={"state": query["state"], "code": CODE})

    body = (await client.get(LOGIN)).json()
    assert (body["logged_in"], body["display_name"]) == (True, None)


async def test_logging_out(client: httpx.AsyncClient, accounts: respx.MockRouter) -> None:
    assert accounts
    query = await start(client)
    await client.post(CALLBACK, json={"state": query["state"], "code": CODE})

    response = await client.delete(LOGIN)

    assert response.status_code == 204
    assert not (await client.get(LOGIN)).json()["logged_in"]


async def test_without_a_return_address_there_is_no_login(world: World) -> None:
    world.redirect_uri = None
    async with serving(build_app(world), world.realm.token()) as client:
        shown = (await client.get(LOGIN)).json()
        response = await client.post(LOGIN)

    assert shown["missing_variables"] == ["UYECAT_API_SPOTIFY_REDIRECT_URI"]
    assert response.json()["code"] == "spotify_login_not_configured"


async def test_the_callback_refuses_what_it_does_not_know_without_repeating_it(
    client: httpx.AsyncClient,
) -> None:
    response = await client.post(CALLBACK, json={"state": "s", "code": CODE, "extra": CODE})

    assert response.status_code == 422
    assert CODE not in response.text


async def test_another_site_cannot_finish_a_login(world: World) -> None:
    application = build_app(world, environment="development", dev_user="demo")
    async with serving(application) as client:
        await client.get("/auth/login")
        response = await client.post(
            CALLBACK, json={"state": "s", "code": CODE}, headers={"Sec-Fetch-Site": "cross-site"}
        )

    assert response.json()["code"] == "cross_site"


def stored(world: World, *scopes: str, lasts: timedelta = timedelta(hours=1)) -> None:
    now = datetime.now(UTC)
    world.scopes = scopes
    world.spotify.token = UserToken("client", ACCESS, REFRESH, now + lasts, scopes, now)


async def test_the_player_is_given_the_access_token_and_nothing_else(
    client: httpx.AsyncClient,
    world: World,
    accounts: respx.MockRouter,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    stored(world, *PLAYER_SCOPES)

    response = await client.post(PLAYER)

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert set(response.json()) == {"access_token", "expires_at"}
    assert response.json()["access_token"] == ACCESS
    assert REFRESH not in response.text
    assert not any(secret in caplog.text for secret in (ACCESS, REFRESH))
    assert not accounts["token"].called


async def test_a_token_about_to_run_out_is_renewed_first(
    client: httpx.AsyncClient,
    world: World,
    accounts: respx.MockRouter,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    stored(world, *PLAYER_SCOPES, lasts=timedelta(minutes=2))
    accounts["token"].respond(
        json={"access_token": "secret-new-access", "refresh_token": "secret-new-refresh"}
        | {"expires_in": 3600}
    )

    response = await client.post(PLAYER)

    assert response.json()["access_token"] == "secret-new-access"
    assert accounts["token"].call_count == 1
    assert world.spotify.token is not None
    assert world.spotify.token.refresh_token == "secret-new-refresh"
    said = response.text + caplog.text
    assert not any(secret in said for secret in (REFRESH, "secret-new-refresh"))
    assert "secret-new-access" not in caplog.text


@pytest.mark.parametrize(
    ("scopes", "code"),
    [
        (None, "spotify_player_not_logged_in"),
        (("user-follow-read", "user-library-read"), "spotify_player_scopes_missing"),
    ],
)
async def test_no_token_without_a_login_that_allows_playing(
    client: httpx.AsyncClient,
    world: World,
    accounts: respx.MockRouter,
    scopes: tuple[str, ...] | None,
    code: str,
) -> None:
    if scopes:
        stored(world, *scopes)

    response = await client.post(PLAYER)

    assert (response.status_code, response.json()["code"]) == (409, code)
    assert not any(secret in response.text for secret in (ACCESS, REFRESH))
    assert not accounts["token"].called


async def test_a_login_made_before_the_player_still_serves_the_scans(
    client: httpx.AsyncClient, world: World
) -> None:
    stored(world, "user-follow-read", "user-library-read")

    login = (await client.get(LOGIN)).json()
    overview = (await client.get(f"{API}/overview")).json()

    assert login["missing_scopes"] == []
    assert login["missing_player_scopes"] == list(PLAYER_SCOPES)
    assert not [item for item in overview["attention"] if item["kind"] == "login_required"]


@pytest.mark.parametrize(
    ("answer", "status", "code"),
    [
        (
            httpx.Response(400, json={"error": "invalid_grant"}),
            409,
            "spotify_player_renewal_refused",
        ),
        (httpx.ConnectError("down"), 503, "spotify_player_unreachable"),
    ],
)
async def test_a_renewal_that_fails_gives_no_token(
    client: httpx.AsyncClient,
    world: World,
    accounts: respx.MockRouter,
    answer: httpx.Response | Exception,
    status: int,
    code: str,
) -> None:
    stored(world, *PLAYER_SCOPES, lasts=timedelta(0))
    if isinstance(answer, Exception):
        accounts["token"].side_effect = answer
    else:
        accounts["token"].return_value = answer

    response = await client.post(PLAYER)

    assert (response.status_code, response.json()["code"]) == (status, code)
    assert not any(secret in response.text for secret in (ACCESS, REFRESH))


async def test_only_the_logged_in_editor_gets_a_token(world: World) -> None:
    stored(world, *PLAYER_SCOPES)
    async with serving(build_app(world)) as anonymous:
        unknown = await anonymous.post(PLAYER)
    async with serving(build_app(world), world.realm.token(roles=[])) as other:
        refused = await other.post(PLAYER)

    assert (unknown.status_code, refused.status_code) == (401, 403)
    assert ACCESS not in unknown.text + refused.text
