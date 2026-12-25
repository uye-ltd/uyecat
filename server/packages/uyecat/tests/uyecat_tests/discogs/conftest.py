import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from uyecat.infra.discogs.client import (
    DiscogsHttpClient,
)
from uyecat.infra.discogs.gateway import (
    DiscogsApiGateway,
)
from uyecat.infra.http.ratelimit import (
    AsyncTokenBucket,
)
from uyecat.settings import (
    DiscogsSettings,
)
from uyecat_tests.helpers import (
    make_discogs_settings,
)

BASE_URL = "https://api.discogs.com"
FIXTURES = Path(__file__).parents[1] / "fixtures" / "discogs"
FROZEN_NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
TOKEN = "t0ken-value"


def load(name: str) -> dict[str, Any]:
    """Read a recorded Discogs response from ``tests/fixtures/discogs``."""
    payload: dict[str, Any] = json.loads((FIXTURES / f"{name}.json").read_text())
    return payload


class RecordingSleeper:
    def __init__(self) -> None:
        self.delays: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.delays.append(seconds)


@pytest.fixture
def discogs_settings() -> DiscogsSettings:
    return make_discogs_settings(
        token=SecretStr(TOKEN), max_retries=3, backoff_base=0.01, backoff_max=0.05
    )


@pytest.fixture
def sleeper() -> RecordingSleeper:
    return RecordingSleeper()


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(timeout=5.0) as client:
        yield client


@pytest.fixture
def client(
    http: httpx.AsyncClient, discogs_settings: DiscogsSettings, sleeper: RecordingSleeper
) -> DiscogsHttpClient:
    return DiscogsHttpClient(
        http,
        discogs_settings,
        bucket=AsyncTokenBucket(1000.0),
        sleep=sleeper,
        now=lambda: FROZEN_NOW,
    )


@pytest.fixture
def gateway(client: DiscogsHttpClient) -> DiscogsApiGateway:
    return DiscogsApiGateway(client, clock=lambda: FROZEN_NOW)
