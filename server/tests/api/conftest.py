from collections.abc import AsyncIterator

import httpx
import pytest

from tests.api.world import (
    World,
    build_app,
    serving,
)


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
async def client(world: World) -> AsyncIterator[httpx.AsyncClient]:
    """Yield a client signed in with a token of the realm."""
    async with serving(build_app(world), world.realm.token()) as client:
        yield client
