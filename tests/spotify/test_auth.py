import httpx
import pytest
import respx
from pydantic import SecretStr

from spotify_scraper.core.settings import ApiSettings
from spotify_scraper.infrastructure.spotify.auth import ClientCredentialsTokenProvider
from spotify_scraper.infrastructure.spotify.errors import SpotifyAuthError
from tests.conftest import make_api_settings

TOKEN_URL = "https://accounts.spotify.com/api/token"


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def provider(
    http: httpx.AsyncClient, api_settings: ApiSettings, clock: FakeClock
) -> ClientCredentialsTokenProvider:
    return ClientCredentialsTokenProvider(http, api_settings, time_source=clock)


def _token_response(access_token: str = "abc", expires_in: int = 3600) -> httpx.Response:
    return httpx.Response(200, json={"access_token": access_token, "expires_in": expires_in})


@respx.mock
async def test_token_is_requested_with_basic_auth(
    provider: ClientCredentialsTokenProvider,
) -> None:
    route = respx.post(TOKEN_URL).mock(return_value=_token_response())

    assert await provider.token() == "abc"
    request = route.calls.last.request
    assert request.headers["Authorization"].startswith("Basic ")
    assert b"grant_type=client_credentials" in request.content


@respx.mock
async def test_token_is_cached_until_it_nears_expiry(
    provider: ClientCredentialsTokenProvider, clock: FakeClock
) -> None:
    route = respx.post(TOKEN_URL).mock(return_value=_token_response(expires_in=3600))

    await provider.token()
    clock.now = 3000.0
    await provider.token()

    assert route.call_count == 1


@respx.mock
async def test_token_is_renewed_before_the_expiry_margin(
    provider: ClientCredentialsTokenProvider, clock: FakeClock
) -> None:
    respx.post(TOKEN_URL).mock(
        side_effect=[_token_response("first", 100), _token_response("second", 100)]
    )

    assert await provider.token() == "first"
    clock.now = 80.0
    assert await provider.token() == "second"


@respx.mock
async def test_forced_refresh_bypasses_the_cache(
    provider: ClientCredentialsTokenProvider,
) -> None:
    respx.post(TOKEN_URL).mock(side_effect=[_token_response("first"), _token_response("second")])

    assert await provider.token() == "first"
    assert await provider.token(force_refresh=True) == "second"


@respx.mock
async def test_rejected_credentials_raise(provider: ClientCredentialsTokenProvider) -> None:
    respx.post(TOKEN_URL).mock(return_value=httpx.Response(400, json={"error": "invalid_client"}))

    with pytest.raises(SpotifyAuthError, match="400"):
        await provider.token()


@respx.mock
async def test_response_without_a_token_raises(
    provider: ClientCredentialsTokenProvider,
) -> None:
    respx.post(TOKEN_URL).mock(return_value=httpx.Response(200, json={"expires_in": 3600}))

    with pytest.raises(SpotifyAuthError, match="no access_token"):
        await provider.token()


@respx.mock
async def test_transport_failure_raises(provider: ClientCredentialsTokenProvider) -> None:
    respx.post(TOKEN_URL).mock(side_effect=httpx.ConnectError("unreachable"))

    with pytest.raises(SpotifyAuthError, match="token request failed"):
        await provider.token()


async def test_missing_credentials_are_reported_before_any_request(
    http: httpx.AsyncClient,
) -> None:
    settings = make_api_settings(client_id="", client_secret=SecretStr(""))
    provider = ClientCredentialsTokenProvider(http, settings)

    with pytest.raises(SpotifyAuthError, match="SPOTIFY_SCRAPER_CLIENT_ID"):
        await provider.token()
