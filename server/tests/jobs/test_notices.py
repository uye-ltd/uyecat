"""What is put into the outbox, and what a message says."""

from uuid import uuid4

import pytest

from tests.jobs.fakes import (
    BANDCAMP,
    DISCOGS,
    SPOTIFY,
    Clock,
    FakeCatalogState,
    FakeJobDatabase,
    artist_job,
)
from uyecat.domain.models import (
    TaskSource,
)
from uyemanager.domain.catalog import (
    BuildState,
)
from uyemanager.jobs.build_queue import (
    BuildQueue,
)
from uyemanager.jobs.manage import (
    ManageJobsUseCase,
)
from uyemanager.jobs.models import (
    Goal,
    Job,
    JobRequest,
    Repeat,
    Subject,
)
from uyemanager.jobs.notices import (
    Notice,
    NoticeKind,
    sentence,
)
from uyemanager.jobs.reparse_queue import (
    ReparseQueue,
    ReparseRequestsUseCase,
)
from uyemanager.jobs.transitions import (
    Outcome,
    Result,
)
from uyemanager.jobs.work_queue import (
    LEASE,
    Lease,
    WorkQueue,
)

DONE = Outcome(Result.succeeded)


def sent(database: FakeJobDatabase) -> list[Notice]:
    return [queued.notice for queued in database.state.notices.values()]


async def take(queue: WorkQueue, source: TaskSource = DISCOGS) -> Lease:
    lease = await queue.claim(source)
    assert lease is not None
    return lease


async def end(queue: WorkQueue, outcome: Outcome = DONE, source: TaskSource = DISCOGS) -> Job:
    return await queue.settle(await take(queue, source), outcome, done=1, total=1, requests=1)


async def test_a_step_that_fails_for_good_is_told_once_without_its_error(
    manage: ManageJobsUseCase, queue: WorkQueue, database: FakeJobDatabase
) -> None:
    job = await manage.create(artist_job(name="burial"))

    await end(queue, Outcome(Result.failed, "404 Secret Discogs Title not found"))

    [notice] = sent(database)
    assert notice.kind is NoticeKind.job_failed
    assert notice.title == "Job failed: All releases by burial"
    assert notice.body.startswith("Discogs: it does not have what was asked for.")
    assert "Secret" not in notice.title + notice.body
    assert (notice.path, notice.silent) == (f"/jobs/{job.id}", False)


async def test_what_may_pass_is_told_only_when_the_attempts_are_spent(
    manage: ManageJobsUseCase, queue: WorkQueue, database: FakeJobDatabase, clock: Clock
) -> None:
    await manage.create(artist_job())

    for _ in range(5):
        await end(queue, Outcome(Result.retry, "503 unavailable"))
        assert sent(database) == []
        clock.pass_(days=1)
    await end(queue, Outcome(Result.retry, "503 unavailable"))

    assert [notice.kind for notice in sent(database)] == [NoticeKind.job_failed]


async def test_the_end_of_a_long_job_is_told_silently(
    manage: ManageJobsUseCase, queue: WorkQueue, database: FakeJobDatabase, clock: Clock
) -> None:
    job = await manage.create(artist_job())
    lease = await take(queue)
    clock.pass_(minutes=125)
    await queue.settle(lease, DONE, done=1, total=1, requests=1)

    [notice] = sent(database)
    assert (notice.kind, notice.silent) == (NoticeKind.job_finished, True)
    assert notice.body == "Succeeded after 2 h 5 min."
    assert notice.path == f"/jobs/{job.id}"


async def test_a_short_job_and_a_cancelled_one_end_in_silence(
    manage: ManageJobsUseCase, queue: WorkQueue, database: FakeJobDatabase, clock: Clock
) -> None:
    await manage.create(artist_job())
    await end(queue)
    job = await manage.create(artist_job())
    lease = await take(queue)
    clock.pass_(hours=3)
    await manage.cancel(job.id)
    await queue.settle(lease, Outcome(Result.unfinished), done=0, total=1, requests=1)

    assert sent(database) == []


@pytest.mark.parametrize("brought_new", [False, True])
async def test_a_repeat_is_told_only_if_it_brought_something(
    manage: ManageJobsUseCase,
    queue: WorkQueue,
    database: FakeJobDatabase,
    clock: Clock,
    brought_new: bool,
) -> None:
    await manage.create(artist_job(), repeat=Repeat.day)
    await end(queue)
    clock.pass_(days=1)
    [run] = await queue.start_due()
    if brought_new:
        database.state.brought_new.add(run.id)

    lease = await take(queue)
    clock.pass_(hours=1)
    await queue.settle(lease, DONE, done=1, total=1, requests=1)

    assert len(sent(database)) == int(brought_new)


async def test_a_kind_that_is_switched_off_is_not_put_in(
    manage: ManageJobsUseCase, queue: WorkQueue, database: FakeJobDatabase
) -> None:
    await manage.change_settings({"notify_failures": False, "notify_long_job_minutes": 0})
    await manage.create(artist_job())
    await end(queue, Outcome(Result.failed, "boom"))
    assert sent(database) == []

    await manage.create(artist_job())
    await end(queue)

    assert [notice.kind for notice in sent(database)] == [NoticeKind.job_finished]


async def test_a_row_of_failing_builds_is_told_once(
    database: FakeJobDatabase, catalog: FakeCatalogState, clock: Clock
) -> None:
    builds = BuildQueue(database, catalog.uows, "w", clock=clock)
    catalog.now = BuildState()

    for _ in range(3):
        owner = await builds.claim(unasked=True)
        assert owner is not None
        await builds.finish(owner, "unexpected ValueError")
        clock.pass_(days=2)

    [notice] = sent(database)
    assert (notice.kind, notice.path) == (NoticeKind.build_failed, "/settings")


async def test_a_build_whose_worker_died_is_told(
    database: FakeJobDatabase, catalog: FakeCatalogState, clock: Clock
) -> None:
    builds = BuildQueue(database, catalog.uows, "w", clock=clock)
    assert await builds.claim(unasked=True)

    clock.pass_(seconds=LEASE.total_seconds() + 1)
    assert await builds.claim(unasked=True) is None

    assert [notice.kind for notice in sent(database)] == [NoticeKind.build_failed]


async def test_a_reparse_that_fails_or_is_lost_is_told(
    database: FakeJobDatabase, clock: Clock
) -> None:
    requests = ReparseRequestsUseCase(database, clock=clock)
    queue = ReparseQueue(database, "w", clock=clock)
    await requests.request()
    owner = await queue.claim()
    assert owner is not None
    await queue.finish(owner, 1, 2, "unexpected ValueError")

    clock.pass_(minutes=1)
    await requests.request()
    assert await queue.claim()
    clock.pass_(seconds=LEASE.total_seconds() + 1)
    assert await queue.claim() is None

    assert [notice.kind for notice in sent(database)] == [NoticeKind.reparse_failed] * 2


def job(request: JobRequest) -> Job:
    return Job(id=uuid4(), request=request, steps=(), created_at=Clock().now)


@pytest.mark.parametrize(
    ("typed", "names", "expected"),
    [
        ("burial", {DISCOGS: "Burial (2)"}, "All releases by burial"),
        ("", {DISCOGS: "Burial (2)"}, "All releases by an artist"),
        ("", {DISCOGS: "Burial (2)", BANDCAMP: "Burial"}, "All releases by Burial"),
        (
            "https://www.discogs.com/artist/1-Name",
            {DISCOGS: "Name", SPOTIFY: "Confirmed"},
            "All releases by Confirmed",
        ),
        ("spotify:artist:abc", {DISCOGS: "Name"}, "All releases by an artist"),
    ],
)
def test_a_name_from_discogs_never_leaves(
    typed: str, names: dict[TaskSource, str], expected: str
) -> None:
    subjects = {source: Subject("1", name) for source, name in names.items()}
    request = JobRequest(Goal.artist_releases, tuple(names), typed, subjects)

    assert sentence(job(request)) == expected


@pytest.mark.parametrize("goal", list(Goal))
def test_every_goal_has_a_sentence(goal: Goal) -> None:
    assert sentence(job(JobRequest(goal, (SPOTIFY,))))
    assert sentence(job(JobRequest(goal, (SPOTIFY,), "typed")))


async def test_a_title_is_one_line_the_service_takes(
    manage: ManageJobsUseCase, queue: WorkQueue, database: FakeJobDatabase
) -> None:
    await manage.create(artist_job(name="a\n\tb\x07" + "c" * 300))
    await end(queue, Outcome(Result.failed, "boom"))

    [notice] = sent(database)
    assert len(notice.title) == 200
    assert notice.title.isprintable()
    assert notice.title.startswith("Job failed: All releases by a b")
