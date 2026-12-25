"""One slice: what the queue learns of it, whatever happens in it."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace

import pytest

from tests.jobs.fakes import (
    DISCOGS,
    Clock,
    artist_job,
)
from tests.worker.fakes import (
    ShakyDatabase,
    attached,
    report,
    until,
    work_until_stopped,
)
from uyecat.domain.models import (
    TaskStatus,
)
from uyemanager.app.resume import (
    ResumeReport,
)
from uyemanager.jobs.manage import (
    ManageJobsUseCase,
)
from uyemanager.jobs.models import (
    Job,
    JobState,
    WaitReason,
)
from uyemanager.jobs.work_queue import (
    Lease,
    WorkQueue,
)
from uyemanager.worker.slices import (
    SliceRun,
    SliceWorker,
)

type RunStep = Callable[[Lease, SliceRun], Awaitable[ResumeReport]]


@pytest.fixture
def database() -> ShakyDatabase:
    return ShakyDatabase()


@pytest.fixture
async def job(manage: ManageJobsUseCase) -> Job:
    return await manage.create(artist_job())


@pytest.fixture
def slices(queue: WorkQueue, clock: Clock) -> Callable[[RunStep], SliceWorker]:
    return lambda run_step: SliceWorker(queue, run_step, heartbeat=0.002, clock=clock)


async def take(queue: WorkQueue) -> Lease:
    lease = await queue.claim(DISCOGS)
    assert lease is not None
    return lease


async def test_every_request_is_counted_once_also_of_a_slice_that_breaks(
    slices: Callable[[RunStep], SliceWorker], queue: WorkQueue, database: ShakyDatabase, job: Job
) -> None:
    async def run_step(lease: Lease, run: SliceRun) -> ResumeReport:
        meter, _ = attached(lease, run)
        for _ in range(3):
            meter.request_count += 2
            await asyncio.sleep(0.005)
        meter.request_count += 1
        raise ValueError("a bug")

    await slices(run_step).work(await take(queue))

    (step,) = database.state.jobs[job.id].steps
    assert (step.state, step.wait_reason) == (JobState.waiting, WaitReason.retry)
    assert (step.failures, step.requests) == (1, 7)
    assert sum(database.state.usage.values()) == 7
    assert database.state.tasks[step.task_id or job.id].status is TaskStatus.failed


async def test_progress_is_stored_while_the_slice_runs(
    slices: Callable[[RunStep], SliceWorker], queue: WorkQueue, database: ShakyDatabase, job: Job
) -> None:
    seen: list[tuple[int, int | None]] = []

    def stored() -> tuple[int, int | None]:
        (step,) = database.state.jobs[job.id].steps
        return step.done, step.total

    async def run_step(_: Lease, run: SliceRun) -> ResumeReport:
        beats = database.state.jobs[job.id].steps[0].heartbeat_at
        await asyncio.sleep(0.01)
        assert beats
        seen.append(stored())  # what an earlier slice did, until there is news
        run.set_total(9)
        run.advance(4)
        await until(lambda: stored() == (4, 9))
        run.advance(5)
        return report()

    lease = await take(queue)
    (step,) = database.state.jobs[job.id].steps
    before = replace(step, done=3, total=8)
    database.state.jobs[job.id] = replace(job, steps=(before,))

    await slices(run_step).work(replace(lease, step=before))

    assert seen == [(3, 8)]
    assert stored() == (9, 9)
    assert database.state.jobs[job.id].state is JobState.succeeded


@pytest.mark.parametrize("ask", ["pause", "cancel"])
async def test_a_slice_ends_when_the_user_pauses_or_cancels_the_job(
    ask: str,
    slices: Callable[[RunStep], SliceWorker],
    queue: WorkQueue,
    manage: ManageJobsUseCase,
    database: ShakyDatabase,
    job: Job,
) -> None:
    work = asyncio.create_task(slices(work_until_stopped).work(await take(queue)))
    await until(lambda: database.state.jobs[job.id].steps[0].done)

    await getattr(manage, ask)(job.id)
    await asyncio.wait_for(work, 5)

    state = JobState.paused if ask == "pause" else JobState.cancelled
    assert database.state.jobs[job.id].state is state


async def test_a_slice_that_lost_its_lease_stops_and_says_nothing(
    slices: Callable[[RunStep], SliceWorker], queue: WorkQueue, database: ShakyDatabase, job: Job
) -> None:
    cancelled = asyncio.Event()

    async def run_step(_: Lease, __: SliceRun) -> ResumeReport:
        (step,) = database.state.jobs[job.id].steps
        taken = replace(step, lease_owner="another")
        database.state.jobs[job.id] = replace(database.state.jobs[job.id], steps=(taken,))
        try:
            await asyncio.sleep(60)
        finally:
            cancelled.set()
        return report()

    await asyncio.wait_for(slices(run_step).work(await take(queue)), 5)

    assert cancelled.is_set()
    (step,) = database.state.jobs[job.id].steps
    assert (step.state, step.lease_owner) == (JobState.running, "another")


async def test_a_database_that_goes_away_neither_ends_the_slice_nor_loses_its_end(
    slices: Callable[[RunStep], SliceWorker], queue: WorkQueue, database: ShakyDatabase, job: Job
) -> None:
    async def run_step(lease: Lease, run: SliceRun) -> ResumeReport:
        meter, _ = attached(lease, run)
        database.away = True
        meter.request_count += 4
        await until(lambda: database.refused >= 2)
        return report()

    work = asyncio.create_task(slices(run_step).work(await take(queue)))
    await until(lambda: database.refused >= 6)
    assert not work.done()
    database.away = False
    await asyncio.wait_for(work, 5)

    (step,) = database.state.jobs[job.id].steps
    assert (step.state, step.requests) == (JobState.succeeded, 4)


async def test_a_worker_that_is_stopping_ends_also_a_slice_that_has_just_begun(
    slices: Callable[[RunStep], SliceWorker], queue: WorkQueue, database: ShakyDatabase, job: Job
) -> None:
    worker = slices(work_until_stopped)
    lease = await take(queue)
    worker.interrupt()

    await asyncio.wait_for(worker.work(lease), 5)

    (step,) = database.state.jobs[job.id].steps
    assert (step.state, step.requests, step.failures) == (JobState.queued, 0, 0)
