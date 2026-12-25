"""The loops of a worker: they run side by side, outlive what fails, and end when told to."""

import asyncio
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import timedelta

import pytest

from tests.jobs.fakes import (
    BANDCAMP,
    DISCOGS,
    NOW,
    SPOTIFY,
    Clock,
    FakeCatalogState,
    artist_job,
)
from tests.worker.fakes import (
    ShakyDatabase,
    attached,
    report,
    until,
    work_until_stopped,
)
from uyecat.app.stop import (
    StopController,
    StopReason,
)
from uyecat.domain.errors import (
    CatalogBuildStoppedError,
)
from uyecat.domain.models import (
    TaskSource,
    TaskStatus,
)
from uyemanager.app.build_catalog import (
    RULES_VERSION,
    CatalogBuildReport,
)
from uyemanager.app.resume import (
    ResumeReport,
)
from uyemanager.domain.catalog import (
    BuildState,
)
from uyemanager.jobs.build_queue import (
    BuildQueue,
    CatalogBuildsUseCase,
)
from uyemanager.jobs.manage import (
    ManageJobsUseCase,
)
from uyemanager.jobs.models import (
    JobState,
    Repeat,
    WaitReason,
)
from uyemanager.jobs.work_queue import (
    LEASE,
    Lease,
    WorkQueue,
)
from uyemanager.worker import (
    worker as loops,
)
from uyemanager.worker.builds import (
    BuildWorker,
)
from uyemanager.worker.slices import (
    SliceRun,
    SliceWorker,
)
from uyemanager.worker.worker import (
    Worker,
)

type RunStep = Callable[[Lease, SliceRun], Awaitable[ResumeReport]]
type Build = Callable[[StopController], Awaitable[CatalogBuildReport]]
type Start = Callable[..., Worker]

SOON = 0.002


async def no_step(_: Lease, __: SliceRun) -> ResumeReport:
    raise AssertionError


async def no_build(_: StopController) -> CatalogBuildReport:
    raise AssertionError


@pytest.fixture(autouse=True)
def _in_a_hurry(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("TIDY_EVERY", "SIGN_EVERY", "_LONGEST_PAUSE", "_LAST_MOMENT"):
        monkeypatch.setattr(loops, name, SOON)


@pytest.fixture
def database() -> ShakyDatabase:
    return ShakyDatabase()


@pytest.fixture
def catalog() -> FakeCatalogState:
    """Return a catalog with nothing to build, unless a test says otherwise."""
    state = FakeCatalogState()
    state.now = BuildState(RULES_VERSION, NOW)
    return state


@pytest.fixture
def make(
    database: ShakyDatabase, catalog: FakeCatalogState, queue: WorkQueue, clock: Clock
) -> Start:
    def _make(
        run_step: RunStep = no_step, build: Build = no_build, *, stop_timeout: float = 5
    ) -> Worker:
        builds = BuildQueue(database, catalog.uows, "worker", clock=clock)
        ticks = iter(range(0, 10**9, 1000))
        return Worker(
            queue,
            SliceWorker(queue, run_step, heartbeat=SOON, clock=clock),
            BuildWorker(builds, build, heartbeat=SOON, time_source=lambda: next(ticks)),
            poll_interval=SOON,
            stop_timeout=stop_timeout,
        )

    return _make


@asynccontextmanager
async def running(worker: Worker) -> AsyncIterator[asyncio.Task[bool]]:
    """Let the worker run, and see that it ends cleanly."""
    task = asyncio.create_task(worker.run())
    yield task
    worker.stop()
    assert await asyncio.wait_for(task, 5)


def states(database: ShakyDatabase) -> list[JobState]:
    return [job.state for job in database.state.jobs.values()]


# -- Side by side ---------------------------------------------------------------------------------


async def test_the_sources_work_at_the_same_time(
    make: Start, manage: ManageJobsUseCase, database: ShakyDatabase
) -> None:
    everyone = asyncio.Barrier(3)

    async def run_step(_: Lease, __: SliceRun) -> ResumeReport:
        await asyncio.wait_for(everyone.wait(), 5)
        return report()

    await manage.create(artist_job(SPOTIFY, DISCOGS, BANDCAMP))

    async with running(make(run_step)):
        await until(lambda: states(database) == [JobState.succeeded])


async def test_what_fails_in_one_source_does_not_stop_the_others(
    make: Start, manage: ManageJobsUseCase, database: ShakyDatabase
) -> None:
    calls: Counter[TaskSource] = Counter()

    async def run_step(lease: Lease, _: SliceRun) -> ResumeReport:
        calls[lease.step.source] += 1
        if lease.step.source is DISCOGS:
            raise ValueError("a bug")
        return report()

    await manage.create(artist_job(DISCOGS))

    async with running(make(run_step)):
        await until(lambda: states(database) == [JobState.waiting])
        for _ in range(3):
            await manage.create(artist_job(SPOTIFY))
        await until(lambda: states(database).count(JobState.succeeded) == 3)
        await asyncio.sleep(0.02)

    assert calls == {DISCOGS: 1, SPOTIFY: 3}


async def test_a_spent_quota_holds_one_source_until_it_resets(
    make: Start, manage: ManageJobsUseCase, database: ShakyDatabase, clock: Clock
) -> None:
    resets_at = NOW + timedelta(hours=20)
    calls: Counter[TaskSource] = Counter()

    async def run_step(lease: Lease, run: SliceRun) -> ResumeReport:
        source = lease.step.source
        calls[source] += 1
        if source is DISCOGS or clock.now >= resets_at:
            return report()
        _, stop = attached(lease, run)
        stop.request(StopReason.quota, resets_at=resets_at)
        return report(TaskStatus.partial, stop_reason=StopReason.quota, error="spent")

    await manage.create(artist_job(SPOTIFY, DISCOGS))

    async with running(make(run_step)):
        await until(lambda: states(database) == [JobState.waiting])
        await asyncio.sleep(0.02)
    (job,) = database.state.jobs.values()
    assert [step.state for step in job.steps] == [JobState.waiting, JobState.succeeded]
    assert (job.steps[0].wait_reason, job.steps[0].not_before) == (WaitReason.quota, resets_at)
    # A new worker knows it too.
    clock.now = resets_at - timedelta(seconds=1)
    async with running(make(run_step)):
        await asyncio.sleep(0.02)
        assert calls == {SPOTIFY: 1, DISCOGS: 1}
        clock.now = resets_at
        await until(lambda: states(database) == [JobState.succeeded])


async def test_a_short_job_passes_a_long_one(
    make: Start, manage: ManageJobsUseCase, database: ShakyDatabase
) -> None:
    order: list[str] = []

    async def run_step(lease: Lease, run: SliceRun) -> ResumeReport:
        name = database.state.jobs[lease.step.job_id].request.query
        order.append(name)
        if name == "short" or order.count("long") == 3:
            return report()
        if len(order) == 1:
            await manage.create(artist_job(name="short"))
        return await work_until_stopped(lease, run)

    await manage.create(artist_job(name="long"), estimated_requests={DISCOGS: 5000})

    async with running(make(run_step)):
        await until(lambda: states(database) == [JobState.succeeded] * 2)

    assert order == ["long", "short", "long", "long"]


async def test_the_housekeeping_starts_repeats_and_takes_back_what_was_lost(
    make: Start, manage: ManageJobsUseCase, queue: WorkQueue, database: ShakyDatabase, clock: Clock
) -> None:
    async def run_step(_: Lease, __: SliceRun) -> ResumeReport:
        return report()

    await manage.create(artist_job(SPOTIFY), repeat=Repeat.day)
    await manage.create(artist_job(DISCOGS))
    assert await queue.claim(DISCOGS)  # by a worker that dies
    async with running(make(run_step)):
        await until(lambda: states(database).count(JobState.succeeded) == 1)
        clock.now += LEASE + timedelta(seconds=1)
        await until(lambda: states(database).count(JobState.waiting) == 1)
        clock.pass_(days=1)
        await until(lambda: states(database) == [JobState.succeeded] * 3)


# -- What goes wrong ------------------------------------------------------------------------------


async def test_a_worker_waits_for_a_database_that_is_away(
    make: Start, manage: ManageJobsUseCase, database: ShakyDatabase
) -> None:
    async def run_step(_: Lease, __: SliceRun) -> ResumeReport:
        return report()

    await manage.create(artist_job(SPOTIFY, DISCOGS))
    database.away = True

    async with running(make(run_step)) as task:
        await until(lambda: database.refused > 20)
        assert not task.done()
        database.away = False
        await until(lambda: states(database) == [JobState.succeeded])


async def test_a_worker_with_a_broken_loop_does_not_go_on_without_it(
    make: Start, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*_: object) -> bool:
        raise asyncio.CancelledError

    worker = make()
    monkeypatch.setattr(worker, "_tidy_up", broken)

    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(worker.run(), 5)


# -- Stopping -------------------------------------------------------------------------------------


async def test_a_stop_lets_the_slice_reach_a_boundary(
    make: Start, manage: ManageJobsUseCase, database: ShakyDatabase
) -> None:
    job = await manage.create(artist_job())

    async with running(make(work_until_stopped)):
        await until(lambda: database.state.jobs[job.id].steps[0].done)

    (step,) = database.state.jobs[job.id].steps
    assert (step.state, step.failures, step.lease_owner) == (JobState.queued, 0, None)
    assert step.requests == step.done > 0


@pytest.mark.parametrize("asked_twice", [True, False])
async def test_a_worker_does_not_wait_for_ever(
    asked_twice: bool, make: Start, manage: ManageJobsUseCase, database: ShakyDatabase
) -> None:
    async def run_step(_: Lease, __: SliceRun) -> ResumeReport:
        await asyncio.sleep(60)
        return report()

    job = await manage.create(artist_job())
    worker = make(run_step, stop_timeout=60 if asked_twice else SOON)
    task = asyncio.create_task(worker.run())
    await until(lambda: database.state.jobs[job.id].steps[0].state is JobState.running)

    worker.stop()
    if asked_twice:
        worker.stop()

    assert await asyncio.wait_for(task, 5) is False
    assert database.state.jobs[job.id].steps[0].state is JobState.running  # until the lease ends


# -- The catalog ----------------------------------------------------------------------------------


async def test_the_catalog_is_built_once_the_queue_is_empty(
    make: Start, manage: ManageJobsUseCase, database: ShakyDatabase, catalog: FakeCatalogState
) -> None:
    built: list[list[JobState]] = []

    async def run_step(_: Lease, __: SliceRun) -> ResumeReport:
        catalog.now = BuildState(RULES_VERSION, NOW, frozenset({"discogs"}))
        await asyncio.sleep(0.01)
        return report()

    async def build(_: StopController) -> CatalogBuildReport:
        built.append(states(database))
        return CatalogBuildReport()

    await manage.create(artist_job())

    async with running(make(run_step, build)):
        await until(lambda: built)
        await asyncio.sleep(0.02)

    # Still due, as the build here changes nothing, and yet there is no second one at once.
    assert built == [[JobState.succeeded]]


async def test_a_build_that_fails_is_noted_and_not_repeated(
    make: Start, database: ShakyDatabase, catalog: FakeCatalogState, clock: Clock
) -> None:
    calls = 0

    async def build(_: StopController) -> CatalogBuildReport:
        nonlocal calls
        calls += 1
        raise ValueError("a bug")

    user = CatalogBuildsUseCase(database, catalog.uows, clock=clock)
    await user.request()

    async with running(make(build=build)):
        await until(lambda: database.state.build.error)
        await asyncio.sleep(0.02)

    shown = await user.show()
    assert calls == 1
    assert (shown.error, shown.requested_at) == ("unexpected ValueError", None)


async def test_a_stop_ends_a_build_and_leaves_it_to_the_next_worker(
    make: Start, database: ShakyDatabase, catalog: FakeCatalogState, clock: Clock
) -> None:
    async def build(stop: StopController) -> CatalogBuildReport:
        await until(stop.check)
        raise CatalogBuildStoppedError("stopped")

    await CatalogBuildsUseCase(database, catalog.uows, clock=clock).request()

    async with running(make(build=build)):
        await until(lambda: database.state.build.lease_owner)

    record = database.state.build
    assert (record.lease_owner, record.requested_at) == (None, NOW)
    assert (record.error, record.failures) == (None, 0)
