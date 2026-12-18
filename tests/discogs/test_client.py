from datetime import timedelta

import httpx
import pytest
import respx
from pydantic import SecretStr

from spotify_scraper.domain.discogs_ports import DiscogsGateway
from spotify_scraper.domain.errors import QuotaExhaustedError
from spotify_scraper.domain.ports import RequestMeter
from spotify_scraper.infra.discogs.client import DiscogsHttpClient, build_http_client
from spotify_scraper.infra.discogs.errors import (
    DiscogsApiError,
    DiscogsAuthRejectedError,
    DiscogsNotFoundError,
    DiscogsRateLimitError,
)
from spotify_scraper.infra.discogs.gateway import DiscogsApiGateway
from tests.conftest import make_discogs_settings
from tests.discogs.conftest import BASE_URL, FROZEN_NOW, TOKEN, RecordingSleeper

ENDPOINT = f"{BASE_URL}/artists/45"


@respx.mock
async def test_success_returns_the_decoded_body(client: DiscogsHttpClient) -> None:
    respx.get(ENDPOINT).mock(return_value=httpx.Response(200, json={"id": 45}))

    assert await client.get("/artists/45") == {"id": 45}
    assert client.request_count == 1


@respx.mock
async def test_token_goes_in_the_authorization_header_only(client: DiscogsHttpClient) -> None:
    route = respx.get(ENDPOINT).mock(return_value=httpx.Response(200, json={}))

    await client.get("/artists/45", {"page": 2, "unused": None})

    request = route.calls.last.request
    assert request.headers["Authorization"] == f"Discogs token={TOKEN}"
    assert TOKEN not in str(request.url)
    assert request.url.params["page"] == "2"
    assert "unused" not in request.url.params


@respx.mock
async def test_no_token_sends_no_authorization_header(
    http: httpx.AsyncClient, sleeper: RecordingSleeper
) -> None:
    anonymous = DiscogsHttpClient(http, make_discogs_settings(), sleep=sleeper)
    route = respx.get(ENDPOINT).mock(return_value=httpx.Response(200, json={}))

    await anonymous.get("/artists/45")

    assert "Authorization" not in route.calls.last.request.headers


def test_rate_defaults_follow_the_token() -> None:
    assert make_discogs_settings().rate_per_minute == 25
    assert make_discogs_settings(token=SecretStr("x")).rate_per_minute == 60
    assert make_discogs_settings(token=SecretStr("x"), requests_per_minute=10).rate_per_minute == 10


def test_default_user_agent_is_httpx_own_and_override_is_honoured() -> None:
    assert "discogs" not in build_http_client(make_discogs_settings()).headers["User-Agent"].lower()
    custom = build_http_client(make_discogs_settings(user_agent="agent/1"))
    assert custom.headers["User-Agent"] == "agent/1"


def test_token_is_never_in_the_settings_repr() -> None:
    settings = make_discogs_settings(token=SecretStr(TOKEN))
    assert TOKEN not in repr(settings)
    assert TOKEN not in str(settings)


@respx.mock
async def test_retry_after_drives_the_pause(
    client: DiscogsHttpClient, sleeper: RecordingSleeper
) -> None:
    respx.get(ENDPOINT).mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "7"}),
            httpx.Response(200, json={"id": 45}),
        ]
    )

    assert await client.get("/artists/45") == {"id": 45}
    assert sleeper.delays == [7.0]
    assert client.request_count == 2


@respx.mock
async def test_429_without_retry_after_waits_out_the_rate_window(
    client: DiscogsHttpClient, sleeper: RecordingSleeper
) -> None:
    respx.get(ENDPOINT).mock(side_effect=[httpx.Response(429), httpx.Response(200, json={})])

    await client.get("/artists/45")

    assert sleeper.delays == [0.05]  # the window, capped by backoff_max


@respx.mock
async def test_a_long_retry_after_stops_instead_of_sleeping(
    client: DiscogsHttpClient, sleeper: RecordingSleeper
) -> None:
    route = respx.get(ENDPOINT).mock(
        return_value=httpx.Response(429, headers={"Retry-After": "7200"})
    )

    with pytest.raises(DiscogsRateLimitError) as excinfo:
        await client.get("/artists/45")

    assert isinstance(excinfo.value, QuotaExhaustedError)
    assert excinfo.value.resets_at == FROZEN_NOW + timedelta(hours=2)
    assert route.call_count == 1
    assert sleeper.delays == []
    assert TOKEN not in str(excinfo.value)


@respx.mock
async def test_5xx_is_retried_with_backoff_then_raised(
    client: DiscogsHttpClient, sleeper: RecordingSleeper
) -> None:
    route = respx.get(ENDPOINT).mock(return_value=httpx.Response(503, json={"message": "down"}))

    with pytest.raises(DiscogsApiError) as excinfo:
        await client.get("/artists/45")

    assert excinfo.value.status_code == 503
    assert route.call_count == 4
    assert len(sleeper.delays) == 3


@respx.mock
async def test_transport_errors_are_retried_then_raised(client: DiscogsHttpClient) -> None:
    respx.get(ENDPOINT).mock(side_effect=httpx.ConnectError("boom"))

    with pytest.raises(DiscogsApiError, match="transport retries exhausted"):
        await client.get("/artists/45")


@respx.mock
@pytest.mark.parametrize(
    ("status", "error"),
    [
        (404, DiscogsNotFoundError),
        (401, DiscogsAuthRejectedError),
        (403, DiscogsAuthRejectedError),
        (400, DiscogsApiError),
    ],
)
async def test_errors_map_to_exceptions_without_retry(
    client: DiscogsHttpClient, status: int, error: type[DiscogsApiError]
) -> None:
    route = respx.get(ENDPOINT).mock(return_value=httpx.Response(status, json={"message": "nope"}))

    with pytest.raises(error, match="nope"):
        await client.get("/artists/45")
    assert route.call_count == 1


@respx.mock
async def test_malformed_body_is_an_api_error(client: DiscogsHttpClient) -> None:
    respx.get(ENDPOINT).mock(return_value=httpx.Response(200, text="<html>"))

    with pytest.raises(DiscogsApiError, match="malformed"):
        await client.get("/artists/45")


def test_client_and_gateway_satisfy_their_ports(
    client: DiscogsHttpClient,
) -> None:
    assert isinstance(client, RequestMeter)
    gateway: DiscogsGateway = DiscogsApiGateway(client)
    assert gateway is not None
