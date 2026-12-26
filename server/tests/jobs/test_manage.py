"""What the user can do with jobs."""

from uuid import uuid4

import pytest

from tests.jobs.fakes import (
    BANDCAMP,
    DEFAULTS,
    DISCOGS,
    NOW,
    SPOTIFY,
    Clock,
    FakeJobDatabase,
    artist_job,
)
from uyemanager.jobs.manage import (
    ManageJobsUseCase,
)
from uyemanager.jobs.models import (
    Depth,
    EventKind,
    Goal,
    InvalidJobError,
    Job,
    JobNotFoundError,
    JobRequest,
    JobState,
    JobStateError,
    Repeat,
    StopRequest,
    Subject,
)
from uyemanager.jobs.settings import (
    InvalidSettingError,
    ScanSettings,
)
from uyemanager.jobs.transitions import (
    Outcome,
    Result,
)
from uyemanager.jobs.work_queue import (
    WorkQueue,
)

SAVED = JobRequest(Goal.saved_albums, (SPOTIFY,), depth=Depth.releases)


async def finish(queue: WorkQueue, result: Result = Result.succeeded) -> Job:
    lease = await queue.claim(DISCOGS)
    assert lease is not None
    return await queue.settle(lease, Outcome(result), done=1, total=1, requests=1)


async def test_a_job_is_queued_with_its_steps_and_its_price(manage: ManageJobsUseCase) -> None:
    job = await manage.create(artist_job(SPOTIFY, DISCOGS), estimated_requests={DISCOGS: 301})
    saved = await manage.create(SAVED, estimated_requests={SPOTIFY: 9000})

    assert [(s.source, s.estimated_requests, s.large) for s in job.steps] == [
        (SPOTIFY, None, False),
        (DISCOGS, 301, True),
    ]
    assert [(s.estimated_requests, s.large) for s in saved.steps] == [(None, False), (9000, True)]
    assert (job.state, job.created_at, job.next_run_at) == (JobState.queued, NOW, None)
    assert await manage.show(job.id) == job
    assert [event.kind for event in await manage.events(job.id)] == [EventKind.created]
    with pytest.raises(JobNotFoundError):
        await manage.show(uuid4())
    with pytest.raises(InvalidJobError):
        await manage.create(JobRequest(Goal.saved_albums, (DISCOGS,)))


async def test_moving_keeps_the_order_the_user_sees(
    manage: ManageJobsUseCase, clock: Clock
) -> None:
    jobs = []
    for name in "abcd":
        jobs.append(await manage.create(artist_job(name=name)))
        clock.pass_(minutes=1)
    a, _, c, d = (job.id for job in jobs)

    async def order() -> str:
        return "".join(job.request.query for job in await manage.queue())

    assert "".join(j.request.query for j in await manage.move(c, a)) == "cabd"
    await manage.move(d, a)
    assert await order() == "cdab"
    await manage.move(c, None)
    assert await order() == "dabc"
    await manage.move(a, c)
    assert await order() == "dbac"
    await manage.move(a, a)
    assert await order() == "dbac"
    # What comes later goes behind what was put first and ahead of what was put last.
    await manage.create(artist_job(name="e"))
    now = await order()
    assert (now[0], now[-1]) == ("d", "c")
    for wrong in ((uuid4(), a), (a, uuid4())):
        with pytest.raises(JobNotFoundError):
            await manage.move(*wrong)
    await manage.cancel(a)
    with pytest.raises(JobStateError, match="over"):
        await manage.move(a, None)


async def test_pausing_continuing_and_cancelling_an_idle_job(manage: ManageJobsUseCase) -> None:
    job = await manage.create(artist_job(SPOTIFY, DISCOGS))

    assert (await manage.pause(job.id)).state is JobState.paused
    assert (await manage.go_on(job.id)).state is JobState.queued
    over = await manage.cancel(job.id)

    assert (over.state, over.finished_at) == (JobState.cancelled, NOW)
    kinds = [event.kind for event in await manage.events(job.id)]
    assert kinds == [
        EventKind.created,
        EventKind.paused,
        EventKind.continued,
        EventKind.cancelled,
        EventKind.step_finished,
        EventKind.step_finished,
        EventKind.finished,
    ]
    for change in (manage.pause, manage.go_on, manage.cancel):
        with pytest.raises(JobStateError, match="over: cancelled"):
            await change(job.id)
    assert await manage.queue() == []
    assert await manage.finished() == ([over], 1)


async def test_a_running_step_is_only_asked_to_stop(
    manage: ManageJobsUseCase, queue: WorkQueue
) -> None:
    job = await manage.create(artist_job())
    lease = await queue.claim(DISCOGS)
    assert lease is not None

    paused = await manage.pause(job.id)

    assert (paused.state, paused.steps[0].stop_request) == (JobState.running, StopRequest.pause)
    events = len(await manage.events())
    assert await manage.pause(job.id) == paused  # asked already
    assert len(await manage.events()) == events
    asked = await queue.heartbeat(lease, done=3, total=9, requests=4)
    assert asked is StopRequest.pause
    done = await queue.settle(lease, Outcome(Result.unfinished), done=4, total=9, requests=1)
    assert (done.state, done.steps[0].done, done.steps[0].requests) == (JobState.paused, 4, 5)


async def test_a_job_is_run_again_as_a_job_of_its_own(
    manage: ManageJobsUseCase, queue: WorkQueue
) -> None:
    first = await manage.create(artist_job(), repeat=Repeat.week)
    await finish(queue, Result.failed)

    again = await manage.run_again(first.id)

    assert (again.request, again.repeat, again.repeat_of) == (first.request, None, None)
    assert again.id != first.id


async def test_a_repeat_can_be_set_changed_and_stopped_from_any_job_of_the_series(
    manage: ManageJobsUseCase, queue: WorkQueue, clock: Clock
) -> None:
    first = await manage.create(artist_job(), repeat=Repeat.day)
    await finish(queue)
    assert (await manage.show(first.id)).next_run_at == NOW.replace(day=2)
    clock.pass_(days=1)
    (second,) = await queue.start_due()

    # The second run carries the repeat, and is not over yet.
    changed = await manage.repeat(first.id, Repeat.month)
    assert (changed.id, changed.repeat, changed.next_run_at) == (second.id, Repeat.month, None)
    assert [job.id for job in await manage.repeats()] == [second.id]
    await finish(queue)
    assert (await manage.show(second.id)).next_run_at == NOW.replace(month=4, day=2)

    stopped = await manage.repeat(second.id, None)
    assert (stopped.repeat, stopped.repeat_anchor, stopped.next_run_at) == (None, None, None)
    assert await manage.repeats() == []

    late = await manage.repeat(first.id, Repeat.week)
    assert (late.id, late.next_run_at) == (first.id, NOW.replace(day=9))


async def test_cancelling_a_run_does_not_stop_the_repeat(manage: ManageJobsUseCase) -> None:
    job = await manage.create(artist_job(), repeat=Repeat.week)

    assert (await manage.cancel(job.id)).next_run_at == NOW.replace(day=8)


async def test_a_single_release_is_not_repeated(manage: ManageJobsUseCase) -> None:
    subject = {BANDCAMP: Subject("https://a.bandcamp.com/album/b", "b")}
    request = JobRequest(Goal.bandcamp_release, (BANDCAMP,), "", subject)
    with pytest.raises(InvalidJobError, match="cannot be repeated"):
        await manage.create(request, repeat=Repeat.week)
    job = await manage.create(request)
    with pytest.raises(InvalidJobError, match="cannot be repeated"):
        await manage.repeat(job.id, Repeat.week)


async def test_only_changed_settings_are_stored(
    manage: ManageJobsUseCase, database: FakeJobDatabase
) -> None:
    assert await manage.settings() == ScanSettings()

    changed = await manage.change_settings({"spotify_daily_ceiling": None, "slice_requests": 200})

    assert changed == await manage.settings() == ScanSettings(spotify_daily_ceiling=None)
    assert database.state.settings == {"spotify_daily_ceiling": None}
    await manage.change_settings({"spotify_daily_ceiling": 3000})
    assert database.state.settings == {}
    with pytest.raises(InvalidSettingError):
        await manage.change_settings({"slice_requests": -1})


async def test_a_spotify_label_job_needs_the_undocumented_search(
    manage: ManageJobsUseCase, database: FakeJobDatabase, clock: Clock
) -> None:
    subjects = {SPOTIFY: Subject("Hyperdub", "Hyperdub")}
    request = JobRequest(Goal.label_releases, (SPOTIFY,), "", subjects)

    with pytest.raises(InvalidJobError, match="UYECAT_ALLOW_UNDOCUMENTED"):
        await manage.create(request)
    assert await manage.queue() == []

    allowed = ManageJobsUseCase(database, defaults=DEFAULTS, allow_undocumented=True, clock=clock)
    assert (await allowed.create(request)).steps
