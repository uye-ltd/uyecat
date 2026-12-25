from collections.abc import AsyncIterator
from datetime import UTC, datetime

import httpx
import pytest
from pydantic import SecretStr

from uyecat.infra.http.ratelimit import (
    AsyncTokenBucket,
)
from uyecat.infra.spotify.client import (
    SpotifyHttpClient,
)
from uyecat.settings import (
    ApiSettings,
)
from uyecat_tests.helpers import (
    make_api_settings,
)

BASE_URL = "https://api.spotify.com/v1"


class StubTokenProvider:
    def __init__(self, token: str = "token-1") -> None:
        self.token_value = token
        self.refresh_count = 0

    async def token(self, *, refused: str | None = None) -> str:
        if refused == self.token_value:
            self.refresh_count += 1
            self.token_value = f"token-{self.refresh_count + 1}"
        return self.token_value


class RecordingSleeper:
    def __init__(self) -> None:
        self.delays: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.delays.append(seconds)


@pytest.fixture
def api_settings() -> ApiSettings:
    return make_api_settings(
        client_id="client",
        client_secret=SecretStr("secret"),
        max_retries=3,
        backoff_base=0.01,
        backoff_max=0.05,
        requests_per_second=1000.0,
    )


@pytest.fixture
def tokens() -> StubTokenProvider:
    return StubTokenProvider()


@pytest.fixture
def sleeper() -> RecordingSleeper:
    return RecordingSleeper()


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(timeout=5.0) as client:
        yield client


# A fixed clock, so a reset instant in a message is assertable.
FROZEN_NOW = datetime(2026, 9, 21, 1, 0, tzinfo=UTC)


@pytest.fixture
def client(
    http: httpx.AsyncClient,
    tokens: StubTokenProvider,
    api_settings: ApiSettings,
    sleeper: RecordingSleeper,
) -> SpotifyHttpClient:
    return SpotifyHttpClient(
        http,
        tokens,
        api_settings,
        bucket=AsyncTokenBucket(1000.0),
        sleep=sleeper,
        now=lambda: FROZEN_NOW,
    )
