"""Asking for stored responses to be parsed again, and the lease of the run."""

import pytest

from tests.jobs.fakes import (
    Clock,
    FakeJobDatabase,
)
from uyemanager.jobs.errors import (
    WORKER_LOST,
)
from uyemanager.jobs.models import (
    LeaseLostError,
)
from uyemanager.jobs.reparse_queue import (
    ReparseQueue,
    ReparseRequestsUseCase,
)


@pytest.fixture
def requests(database: FakeJobDatabase, clock: Clock) -> ReparseRequestsUseCase:
    return ReparseRequestsUseCase(database, clock=clock)


@pytest.fixture
def queue(database: FakeJobDatabase, clock: Clock) -> ReparseQueue:
    return ReparseQueue(database, "worker", clock=clock)


async def test_one_run_at_a_time(
    requests: ReparseRequestsUseCase, queue: ReparseQueue, clock: Clock
) -> None:
    assert await queue.claim() is None
    asked = await requests.request()
    lease = await queue.claim()
    assert lease
    clock.pass_(minutes=1)
    await queue.heartbeat(lease, 5, 10)
    again = await requests.request()

    assert again.requested_at == asked.requested_at
    assert (again.done, again.total) == (5, 10)
    assert await queue.claim() is None
    await queue.finish(lease, 10, 10)
    over = await requests.show()
    assert not over.under_way
    assert (over.done, over.error) == (10, None)


async def test_a_run_that_was_stopped_is_started_over(
    requests: ReparseRequestsUseCase, queue: ReparseQueue
) -> None:
    await requests.request()
    lease = await queue.claim()
    assert lease
    await queue.heartbeat(lease, 5, 10)

    await queue.give_back(lease)
    second = await queue.claim()

    assert second
    assert (await requests.show()).done == 0
    with pytest.raises(LeaseLostError):
        await queue.finish(lease, 10, 10)


async def test_the_run_of_a_lost_worker_has_failed(
    requests: ReparseRequestsUseCase, queue: ReparseQueue, clock: Clock
) -> None:
    await requests.request()
    assert await queue.claim()
    clock.pass_(minutes=3)

    assert await queue.claim() is None

    record = await requests.show()
    assert (record.under_way, record.error) == (False, WORKER_LOST)
