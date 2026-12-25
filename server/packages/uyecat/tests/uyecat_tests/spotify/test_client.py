import asyncio
from datetime import timedelta

import httpx
import pytest
import respx

from uyecat.infra.http.ratelimit import (
    AsyncTokenBucket,
)
from uyecat.infra.spotify.auth import (
    ClientCredentialsTokenProvider,
)
from uyecat.infra.spotify.client import (
    SpotifyHttpClient,
    build_http_client,
)
from uyecat.infra.spotify.errors import (
    SpotifyApiError,
    SpotifyEndpointRetiredError,
    SpotifyNotFoundError,
    SpotifyRateLimitError,
)
from uyecat.settings import (
    ApiSettings,
)
from uyecat_tests.spotify.conftest import (
    BASE_URL,
    FROZEN_NOW,
    RecordingSleeper,
    StubTokenProvider,
)

ENDPOINT = f"{BASE_URL}/artists/abc"


@respx.mock
async def test_successful_request_returns_the_decoded_body(client: SpotifyHttpClient) -> None:
    respx.get(ENDPOINT).mock(return_value=httpx.Response(200, json={"id": "abc"}))

    assert await client.get("/artists/abc") == {"id": "abc"}


@respx.mock
async def test_bearer_token_is_attached(
    client: SpotifyHttpClient, tokens: StubTokenProvider
) -> None:
    route = respx.get(ENDPOINT).mock(return_value=httpx.Response(200, json={}))

    await client.get("/artists/abc")

    assert route.calls.last.request.headers["Authorization"] == f"Bearer {tokens.token_value}"


@respx.mock
async def test_none_valued_params_are_dropped(client: SpotifyHttpClient) -> None:
    route = respx.get(ENDPOINT).mock(return_value=httpx.Response(200, json={}))

    await client.get("/artists/abc", {"market": None, "limit": 10})

    assert route.calls.last.request.url.params.get("market") is None
    assert route.calls.last.request.url.params["limit"] == "10"


@respx.mock
async def test_retry_after_header_drives_the_pause(
    client: SpotifyHttpClient, sleeper: RecordingSleeper
) -> None:
    respx.get(ENDPOINT).mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "7"}),
            httpx.Response(200, json={"id": "abc"}),
        ]
    )

    assert await client.get("/artists/abc") == {"id": "abc"}
    assert sleeper.delays == [7.0]


@respx.mock
async def test_throttling_without_a_header_backs_off(
    client: SpotifyHttpClient, sleeper: RecordingSleeper
) -> None:
    respx.get(ENDPOINT).mock(
        side_effect=[httpx.Response(429), httpx.Response(200, json={})],
    )

    await client.get("/artists/abc")

    assert len(sleeper.delays) == 1
    assert sleeper.delays[0] > 0


@respx.mock
async def test_unparsable_retry_after_falls_back_to_backoff(
    client: SpotifyHttpClient, sleeper: RecordingSleeper
) -> None:
    respx.get(ENDPOINT).mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}),
            httpx.Response(200, json={}),
        ]
    )

    await client.get("/artists/abc")

    assert len(sleeper.delays) == 1


@respx.mock
async def test_server_errors_are_retried(
    client: SpotifyHttpClient, sleeper: RecordingSleeper
) -> None:
    respx.get(ENDPOINT).mock(
        side_effect=[
            httpx.Response(502),
            httpx.Response(503),
            httpx.Response(200, json={"id": "abc"}),
        ]
    )

    assert await client.get("/artists/abc") == {"id": "abc"}
    assert len(sleeper.delays) == 2


@respx.mock
async def test_transport_errors_are_retried(
    client: SpotifyHttpClient, sleeper: RecordingSleeper
) -> None:
    respx.get(ENDPOINT).mock(
        side_effect=[httpx.ConnectTimeout("boom"), httpx.Response(200, json={})]
    )

    await client.get("/artists/abc")

    assert len(sleeper.delays) == 1


@respx.mock
async def test_retries_are_bounded(client: SpotifyHttpClient) -> None:
    route = respx.get(ENDPOINT).mock(return_value=httpx.Response(503))

    with pytest.raises(SpotifyApiError) as caught:
        await client.get("/artists/abc")

    assert not isinstance(caught.value, SpotifyRateLimitError)
    assert caught.value.status_code == 503
    assert route.call_count == 4  # max_retries=3 plus the initial attempt


@respx.mock
async def test_unauthorized_triggers_exactly_one_refresh(
    client: SpotifyHttpClient, tokens: StubTokenProvider
) -> None:
    route = respx.get(ENDPOINT).mock(
        side_effect=[httpx.Response(401), httpx.Response(200, json={})]
    )

    await client.get("/artists/abc")

    assert tokens.refresh_count == 1
    assert route.calls[1].request.headers["Authorization"] == "Bearer token-2"


@respx.mock
async def test_a_token_refused_many_times_is_renewed_once(
    http: httpx.AsyncClient, api_settings: ApiSettings
) -> None:
    """Requests waiting for their turn go out with the new token, the refused ones retry."""
    issued = respx.post(api_settings.token_url).mock(
        side_effect=[httpx.Response(200, json={"access_token": f"token-{n}"}) for n in range(1, 30)]
    )

    async def answer(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.001)
        stale = request.headers["Authorization"] == "Bearer token-1"
        return httpx.Response(401 if stale else 200, json={})

    route = respx.get(ENDPOINT).mock(side_effect=answer)
    client = SpotifyHttpClient(
        http,
        ClientCredentialsTokenProvider(http, api_settings),
        api_settings,
        bucket=AsyncTokenBucket(1000.0),
    )

    await asyncio.gather(*(client.get("/artists/abc") for _ in range(20)))

    assert issued.call_count == 2
    # Only what was in flight with the old token had to be sent twice.
    assert route.call_count <= 20 + api_settings.concurrency


@respx.mock
async def test_persistent_unauthorized_is_raised(client: SpotifyHttpClient) -> None:
    respx.get(ENDPOINT).mock(return_value=httpx.Response(401, json={"error": {"message": "nope"}}))

    with pytest.raises(SpotifyApiError) as excinfo:
        await client.get("/artists/abc")

    assert excinfo.value.status_code == 401
    assert excinfo.value.message == "nope"


@respx.mock
async def test_missing_resource_raises_not_found(client: SpotifyHttpClient) -> None:
    respx.get(ENDPOINT).mock(
        return_value=httpx.Response(404, json={"error": {"status": 404, "message": "not found"}})
    )

    with pytest.raises(SpotifyNotFoundError):
        await client.get("/artists/abc")


@pytest.mark.parametrize("status", [403, 410])
@respx.mock
async def test_retired_endpoints_raise_their_own_error(
    client: SpotifyHttpClient, status: int
) -> None:
    respx.get(ENDPOINT).mock(return_value=httpx.Response(status, json={}))

    with pytest.raises(SpotifyEndpointRetiredError):
        await client.get("/artists/abc")


@respx.mock
async def test_client_errors_surface_the_api_message(client: SpotifyHttpClient) -> None:
    respx.get(ENDPOINT).mock(
        return_value=httpx.Response(400, json={"error": {"message": "Invalid limit"}})
    )

    with pytest.raises(SpotifyApiError) as excinfo:
        await client.get("/artists/abc")

    assert "Invalid limit" in str(excinfo.value)


@respx.mock
async def test_non_json_error_body_falls_back_to_text(client: SpotifyHttpClient) -> None:
    respx.get(ENDPOINT).mock(return_value=httpx.Response(400, text="gateway says no"))

    with pytest.raises(SpotifyApiError) as excinfo:
        await client.get("/artists/abc")

    assert "gateway says no" in str(excinfo.value)


@respx.mock
async def test_malformed_success_body_is_rejected(client: SpotifyHttpClient) -> None:
    respx.get(ENDPOINT).mock(return_value=httpx.Response(200, text="<html/>"))

    with pytest.raises(SpotifyApiError, match="malformed JSON"):
        await client.get("/artists/abc")


@respx.mock
async def test_json_array_body_is_rejected(client: SpotifyHttpClient) -> None:
    respx.get(ENDPOINT).mock(return_value=httpx.Response(200, json=[1, 2]))

    with pytest.raises(SpotifyApiError, match="JSON object"):
        await client.get("/artists/abc")


@respx.mock
async def test_absolute_urls_are_used_verbatim(client: SpotifyHttpClient) -> None:
    route = respx.get("https://api.spotify.com/v1/next-page").mock(
        return_value=httpx.Response(200, json={})
    )

    await client.get("https://api.spotify.com/v1/next-page")

    assert route.called


async def test_build_http_client_asks_for_json(api_settings: ApiSettings) -> None:
    async with build_http_client(api_settings) as http:
        assert http.headers["Accept"] == "application/json"
        assert http.timeout.read == api_settings.timeout


@respx.mock
async def test_a_short_retry_after_is_honoured(
    client: SpotifyHttpClient, sleeper: RecordingSleeper
) -> None:
    respx.get(ENDPOINT).mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "30"}),
            httpx.Response(200, json={}),
        ]
    )

    await client.get("/artists/abc")

    assert sleeper.delays == [30.0]


@respx.mock
async def test_an_exhausted_quota_stops_instead_of_sleeping(
    client: SpotifyHttpClient, sleeper: RecordingSleeper
) -> None:
    """Spotify answers a spent daily quota with hours; sleeping it off looks like a hang."""
    respx.get(ENDPOINT).mock(return_value=httpx.Response(429, headers={"Retry-After": "85014"}))

    with pytest.raises(SpotifyRateLimitError) as excinfo:
        await client.get("/artists/abc")

    assert "23.6h" in str(excinfo.value)
    assert "quota looks exhausted" in str(excinfo.value)
    assert sleeper.delays == []


@respx.mock
async def test_the_refusal_names_the_moment_it_lifts(
    client: SpotifyHttpClient,
) -> None:
    """An operator has to decide when to come back; a duration makes them do the sum."""
    respx.get(ENDPOINT).mock(return_value=httpx.Response(429, headers={"Retry-After": "2831"}))

    with pytest.raises(SpotifyRateLimitError) as excinfo:
        await client.get("/artists/abc")

    assert excinfo.value.resets_at == FROZEN_NOW + timedelta(seconds=2831)
    assert excinfo.value.endpoint == "/artists/abc"
    assert "until 01:47 UTC" in str(excinfo.value)


@respx.mock
async def test_the_wait_ceiling_is_configurable(
    http: httpx.AsyncClient,
    tokens: StubTokenProvider,
    api_settings: ApiSettings,
    sleeper: RecordingSleeper,
) -> None:
    patient = SpotifyHttpClient(
        http,
        tokens,
        api_settings.model_copy(update={"max_retry_after": 100_000.0}),
        bucket=AsyncTokenBucket(1000.0),
        sleep=sleeper,
    )
    respx.get(ENDPOINT).mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "85014"}),
            httpx.Response(200, json={}),
        ]
    )

    await patient.get("/artists/abc")

    assert sleeper.delays == [85014.0]


@respx.mock
async def test_a_429_holds_back_the_other_requests(
    http: httpx.AsyncClient, tokens: StubTokenProvider, api_settings: ApiSettings
) -> None:
    waiting, over = asyncio.Event(), asyncio.Event()

    async def sleep(_: float) -> None:
        waiting.set()
        await over.wait()

    client = SpotifyHttpClient(
        http, tokens, api_settings, bucket=AsyncTokenBucket(1000.0), sleep=sleep
    )
    respx.get(ENDPOINT).mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "7"}),
            httpx.Response(200, json={}),
        ]
    )
    other = respx.get(f"{BASE_URL}/artists/other").mock(return_value=httpx.Response(200, json={}))

    refused = asyncio.create_task(client.get("/artists/abc"))
    await waiting.wait()
    held = asyncio.create_task(client.get("/artists/other"))
    await asyncio.sleep(0.05)
    assert not other.called

    over.set()
    await asyncio.gather(refused, held)
    assert other.called
    assert client.request_count == 3
