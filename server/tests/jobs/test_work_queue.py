"""What a worker sees of the queue."""

from datetime import timedelta

import pytest

from tests.jobs.fakes import (
    DISCOGS,
    NOW,
    SPOTIFY,
    Clock,
    FakeJobDatabase,
    artist_job,
)
from uyecat.domain.models import (
    TaskKind,
    TaskSource,
    TaskStatus,
)
from uyemanager.jobs.errors import (
    WORKER_LOST,
)
from uyemanager.jobs.manage import (
    ManageJobsUseCase,
)
from uyemanager.jobs.models import (
    Depth,
    EventKind,
    Goal,
    JobRequest,
    JobState,
    LeaseLostError,
    Repeat,
    StopRequest,
    WaitReason,
)
from uyemanager.jobs.transitions import (
    Outcome,
    Result,
)
from uyemanager.jobs.usage import (
    hour_of,
)
from uyemanager.jobs.work_queue import (
    LEASE,
    Lease,
    WorkQueue,
)

SAVED = JobRequest(Goal.saved_albums, (SPOTIFY,), depth=Depth.releases)
UNFINISHED = Outcome(Result.unfinished)
DONE = Outcome(Result.succeeded)


async def take(queue: WorkQueue, source: TaskSource = DISCOGS) -> Lease:
    lease = await queue.claim(source)
    assert lease is not None
    return lease


async def test_a_claim_stores_the_task_that_is_to_be_resumed(
    manage: ManageJobsUseCase, queue: WorkQueue, database: FakeJobDatabase
) -> None:
    assert await queue.claim(DISCOGS) is None
    job = await manage.create(artist_job(SPOTIFY, DISCOGS))

    lease = await take(queue)

    assert (lease.task.kind, lease.task.target) == (TaskKind.artist_catalog, "42")
    assert lease.task.status is TaskStatus.running
    assert lease.task.params == dict(job.steps[1].params)
    assert (lease.step.task_id, lease.max_requests) == (lease.task.id, 200)
    assert database.state.tasks[lease.task.id] == lease.task
    # One step of a source at a time, and sources side by side.
    await manage.create(artist_job())
    assert await queue.claim(DISCOGS) is None
    assert (await take(queue, SPOTIFY)).step.source is SPOTIFY


async def test_the_next_slice_goes_on_with_the_same_task(
    manage: ManageJobsUseCase, queue: WorkQueue
) -> None:
    job = await manage.create(artist_job())
    first = await take(queue)
    await queue.settle(first, UNFINISHED, done=1, total=5, requests=7)

    second = await take(queue)

    assert second.task.id == first.task.id
    assert second.task.status is TaskStatus.partial  # closed: the use case had not done so
    assert (second.step.done, second.step.total, second.step.requests) == (1, 5, 7)
    assert second.step.lease_owner != first.step.lease_owner
    starts = [e for e in await manage.events(job.id) if e.kind is EventKind.step_started]
    assert len(starts) == 1


async def test_a_long_step_lets_short_ones_go_first(
    manage: ManageJobsUseCase, queue: WorkQueue, clock: Clock
) -> None:
    long = await manage.create(artist_job(name="long"))
    clock.pass_(minutes=1)
    short = await manage.create(artist_job(name="short"))
    lease = await take(queue)
    assert lease.step.job_id == long.id
    job = await queue.settle(lease, UNFINISHED, done=1, total=99, requests=301)
    assert job.steps[0].large

    assert (await take(queue)).step.job_id == short.id


async def test_a_step_waits_for_the_one_before_it(
    manage: ManageJobsUseCase, queue: WorkQueue, clock: Clock
) -> None:
    await manage.create(SAVED)
    scan = await take(queue, SPOTIFY)
    assert scan.step.kind is TaskKind.saved_albums
    until = NOW + timedelta(hours=2)
    outcome = Outcome(Result.quota, "spent", until)
    job = await queue.settle(scan, outcome, done=1, total=None, requests=1)
    assert (job.state, job.steps[0].wait_reason) == (JobState.waiting, WaitReason.quota)
    assert await queue.claim(SPOTIFY) is None

    clock.now = until
    await queue.settle(await take(queue, SPOTIFY), DONE, done=1, total=1, requests=1)
    assert (await take(queue, SPOTIFY)).step.kind is TaskKind.deepen


async def test_the_daily_ceiling_holds_large_steps_only(
    manage: ManageJobsUseCase, queue: WorkQueue, clock: Clock, database: FakeJobDatabase
) -> None:
    await manage.change_settings({"discogs_daily_ceiling": 500, "large_job_requests": 100})
    big = await manage.create(artist_job(name="big"), estimated_requests={DISCOGS: 9000})
    lease = await take(queue)
    await queue.heartbeat(lease, done=1, total=None, requests=250)
    await queue.settle(lease, UNFINISHED, done=2, total=None, requests=51)
    assert database.state.usage == {(DISCOGS, hour_of(NOW), True): 301}

    small = await manage.create(artist_job(name="small"))
    assert (await take(queue)).step.job_id == small.id
    await manage.cancel(small.id)
    assert await queue.recover() == 0
    clock.pass_(minutes=5)
    await queue.recover()

    assert await queue.claim(DISCOGS) is None
    (held,) = (await manage.show(big.id)).steps
    frees = hour_of(NOW) + timedelta(hours=25)
    assert (held.state, held.wait_reason) == (JobState.waiting, WaitReason.daily_ceiling)
    assert held.not_before == frees
    event = (await manage.events(big.id))[-1]
    assert (event.kind, event.data["until"]) == (EventKind.step_waiting, frees.isoformat())

    # A higher ceiling counts at once.
    await manage.change_settings({"discogs_daily_ceiling": 5000})
    assert (await take(queue)).step.job_id == big.id


async def test_a_step_that_ends_takes_its_task_along(
    manage: ManageJobsUseCase, queue: WorkQueue, database: FakeJobDatabase
) -> None:
    await manage.create(artist_job())
    lease = await take(queue)
    database.state.tasks[lease.task.id].counters = {"releases_fetched": 3}

    job = await queue.settle(lease, Outcome(Result.failed, "no"), done=0, total=0, requests=0)

    task = database.state.tasks[lease.task.id]
    assert (task.status, task.error, task.finished_at) == (TaskStatus.failed, "no", NOW)
    assert (job.state, job.steps[0].counters) == (JobState.failed, {"releases_fetched": 3})
    assert database.state.usage == {}
    with pytest.raises(LeaseLostError):
        await queue.settle(lease, DONE, done=0, total=0, requests=0)


@pytest.mark.parametrize(
    ("status", "asked", "state"),
    [
        (TaskStatus.running, None, JobState.waiting),
        (TaskStatus.failed, None, JobState.waiting),
        (TaskStatus.partial, None, JobState.queued),
        (TaskStatus.succeeded, None, JobState.succeeded),
        (TaskStatus.running, StopRequest.pause, JobState.paused),
        (TaskStatus.running, StopRequest.cancel, JobState.cancelled),
    ],
)
async def test_the_step_of_a_dead_worker_is_taken_back(
    manage: ManageJobsUseCase,
    queue: WorkQueue,
    clock: Clock,
    database: FakeJobDatabase,
    status: TaskStatus,
    asked: StopRequest | None,
    state: JobState,
) -> None:
    job = await manage.create(artist_job())
    lease = await take(queue)
    database.state.tasks[lease.task.id].status = status
    if asked:
        await (manage.pause if asked is StopRequest.pause else manage.cancel)(job.id)
    clock.now += LEASE
    assert await queue.recover() == 0  # not a moment too early
    clock.pass_(seconds=1)

    assert await queue.recover() == 1

    (step,) = (await manage.show(job.id)).steps
    assert step.state is state
    assert step.failures == (state in {JobState.waiting, JobState.paused})
    if status is TaskStatus.running:
        assert step.error == database.state.tasks[lease.task.id].error == WORKER_LOST
    with pytest.raises(LeaseLostError):
        await queue.heartbeat(lease, done=0, total=0, requests=0)
    assert await queue.recover() == 0


async def test_a_heartbeat_keeps_the_lease(
    manage: ManageJobsUseCase, queue: WorkQueue, clock: Clock
) -> None:
    await manage.create(artist_job())
    lease = await take(queue)
    for _ in range(3):
        clock.now += LEASE
        assert await queue.heartbeat(lease, done=0, total=None, requests=0) is None
        assert await queue.recover() == 0


async def test_missed_runs_are_run_once(
    manage: ManageJobsUseCase, queue: WorkQueue, clock: Clock
) -> None:
    first = await manage.create(artist_job(), repeat=Repeat.day)
    await queue.settle(await take(queue), DONE, done=1, total=1, requests=1)
    assert await queue.start_due() == []
    clock.pass_(days=5, hours=1)

    (second,) = await queue.start_due()

    assert await queue.start_due() == []
    assert (second.repeat, second.repeat_of, second.repeat_anchor) == (Repeat.day, first.id, NOW)
    assert second.request == first.request
    assert (await manage.show(first.id)).repeat is None
    await queue.settle(await take(queue), DONE, done=1, total=1, requests=1)
    assert (await manage.show(second.id)).next_run_at == NOW + timedelta(days=6)
    clock.pass_(days=1)
    (third,) = await queue.start_due()
    assert third.repeat_of == first.id


async def test_a_repeat_passes_over_what_the_user_has_hidden(
    manage: ManageJobsUseCase, queue: WorkQueue, clock: Clock, database: FakeJobDatabase
) -> None:
    first = await manage.create(artist_job(), repeat=Repeat.day)
    await queue.settle(await take(queue), DONE, done=1, total=1, requests=1)
    subject = first.request.subjects[DISCOGS]
    database.state.hidden.add((DISCOGS, subject.key))
    clock.pass_(days=1, hours=1)

    assert await queue.start_due() == []

    kept = await manage.show(first.id)
    assert (kept.repeat, kept.next_run_at) == (Repeat.day, NOW + timedelta(days=2))
    events = await manage.events(first.id)
    assert (events[-1].kind, events[-1].data) == (
        EventKind.skipped_hidden,
        {"sources": ["discogs"]},
    )
    database.state.hidden.clear()
    clock.pass_(days=1)
    (run,) = await queue.start_due()
    assert [step.source for step in run.steps] == [DISCOGS]
