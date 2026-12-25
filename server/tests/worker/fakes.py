"""Steps and builds that do what a test tells them, and a database that can go away."""

import asyncio
from collections.abc import Callable
from typing import Any

import pytest

from tests.jobs.fakes import (
    FakeJobDatabase,
    FakeJobUnitOfWork,
)
from uyecat.app.scrape_discogs import (
    DiscogsReport,
)
from uyecat.app.stop import (
    RunLimits,
    StopController,
)
from uyecat.domain.discogs import (
    DiscogsTarget,
)
from uyecat.domain.errors import (
    DatabaseUnavailableError,
)
from uyecat.domain.models import (
    TaskStatus,
)
from uyemanager.jobs.work_queue import (
    Lease,
)
from uyemanager.worker.slices import (
    SliceRun,
)


class Meter:
    def __init__(self) -> None:
        self.request_count = 0


def report(status: TaskStatus = TaskStatus.succeeded, **kwargs: Any) -> DiscogsReport:  # noqa: ANN401
    return DiscogsReport(DiscogsTarget.artist, 42, status, **kwargs)


def attached(lease: Lease, run: SliceRun) -> tuple[Meter, StopController]:
    """Open the client of a slice."""
    meter = Meter()
    stop = StopController(RunLimits(max_requests=lease.max_requests), meter=meter)
    run.attach(stop)
    return meter, stop


async def work_until_stopped(lease: Lease, run: SliceRun) -> DiscogsReport:
    """Behave as a use case with much to do: one request an item, a look at the stop after each."""
    meter, stop = attached(lease, run)
    while (reason := stop.check()) is None:
        meter.request_count += 1
        run.advance()
        await asyncio.sleep(0.001)
    counters = {"releases": lease.step.done + run.done}
    return report(TaskStatus.partial, stop_reason=reason, counters=counters)


async def until(happened: Callable[[], object]) -> None:
    for _ in range(5000):
        if happened():
            return
        await asyncio.sleep(0.001)
    pytest.fail("it has not happened")


class ShakyDatabase(FakeJobDatabase):
    """Refuses connections while it is away."""

    def __init__(self) -> None:
        super().__init__()
        self.away = False
        self.refused = 0

    def __call__(self) -> FakeJobUnitOfWork:
        if self.away:
            self.refused += 1
            raise DatabaseUnavailableError("away")
        return super().__call__()
