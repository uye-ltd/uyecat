"""The reparse loop of a worker."""

import asyncio

from tests.jobs.fakes import (
    Clock,
    FakeJobDatabase,
)
from uyecat.app.stop import (
    StopController,
)
from uyemanager.app.reparse import (
    Progress,
)
from uyemanager.jobs.reparse_queue import (
    ReparseQueue,
    ReparseRequestsUseCase,
)
from uyemanager.worker.reparse import (
    ReparseWorker,
)


async def run(reparse: object, *, interrupt: bool = False) -> ReparseRequestsUseCase:
    database, clock = FakeJobDatabase(), Clock()
    requests = ReparseRequestsUseCase(database, clock=clock)
    worker = ReparseWorker(
        ReparseQueue(database, "worker", clock=clock),
        reparse,  # type: ignore[arg-type]
        heartbeat=0.002,
    )
    assert not await worker.work()
    await requests.request()
    if interrupt:
        worker.interrupt()
    assert await worker.work()
    return requests


async def test_a_run_reports_how_far_it_came() -> None:
    async def reparse(_: StopController, progress: Progress) -> None:
        progress(3, 4)
        await asyncio.sleep(0.01)
        progress(4, 4)

    record = await (await run(reparse)).show()

    assert (record.under_way, record.done, record.total, record.error) == (False, 4, 4, None)


async def test_a_run_that_fails_is_noted() -> None:
    async def reparse(_: StopController, __: Progress) -> None:
        raise RuntimeError("stored content must not be quoted")

    record = await (await run(reparse)).show()

    assert not record.under_way
    assert record.error == "unexpected RuntimeError"


async def test_a_stopped_worker_leaves_the_run_to_the_next() -> None:
    async def reparse(stop: StopController, _: Progress) -> None:
        stop.check()

    record = await (await run(reparse, interrupt=True)).show()

    assert record.requested_at is not None
    assert record.lease_owner is None
