"""The job queue on a real database: what only Postgres can show."""

import asyncio
from collections.abc import AsyncIterator, Callable
from dataclasses import replace
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from tests.app.fakes import (
    RecordingProgress,
)
from tests.app.fakes_discogs import (
    FakeDiscogsGateway,
)
from tests.jobs.fakes import (
    BANDCAMP,
    DEFAULTS,
    DISCOGS,
    NOW,
    SPOTIFY,
    Clock,
    FakeCatalogState,
    artist_job,
)
from uyecat.app.scrape_discogs import (
    ScrapeDiscogsUseCase,
)
from uyecat.app.stop import (
    RunLimits,
    StopController,
)
from uyecat.domain.discogs import (
    DiscogsArtist,
    DiscogsRelease,
    ListedRelease,
    ListingPage,
)
from uyecat.domain.models import (
    TaskSource,
    TaskStatus,
)
from uyecat.domain.ports import (
    UnitOfWorkFactory,
)
from uyemanager.app.resume import (
    DiscogsResumeSpec,
    prepare_resume,
)
from uyemanager.infra.db.discogs.uow import (
    SqlAlchemyDiscogsUnitOfWork,
)
from uyemanager.infra.db.engine import (
    create_session_factory,
)
from uyemanager.infra.db.jobs.uow import (
    SqlAlchemyJobUnitOfWork,
)
from uyemanager.jobs.build_queue import (
    BuildQueue,
    CatalogBuildsUseCase,
)
from uyemanager.jobs.manage import (
    ManageJobsUseCase,
)
from uyemanager.jobs.models import (
    Depth,
    EventKind,
    Goal,
    Job,
    JobRequest,
    JobState,
    LeaseLostError,
    OptionValue,
    Repeat,
    SourceBusyError,
    StopRequest,
    Subject,
    WaitReason,
)
from uyemanager.jobs.settings import (
    ScanSettings,
)
from uyemanager.jobs.transitions import (
    Outcome,
    Result,
    claim,
)
from uyemanager.jobs.usage import (
    hour_of,
)
from uyemanager.jobs.work_queue import (
    LEASE,
    Lease,
    WorkQueue,
)

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

type Factory = async_sessionmaker[AsyncSession]
type Uows = Callable[[], SqlAlchemyJobUnitOfWork]

DONE = Outcome(Result.succeeded)
UNFINISHED = Outcome(Result.unfinished)
SAVED = JobRequest(Goal.saved_albums, (SPOTIFY,), depth=Depth.releases)


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def uows(session_factory: Factory) -> Uows:
    return lambda: SqlAlchemyJobUnitOfWork(session_factory)


@pytest.fixture
def manage(uows: Uows, clock: Clock) -> ManageJobsUseCase:
    return ManageJobsUseCase(uows, defaults=DEFAULTS, clock=clock)


@pytest.fixture
def worker(uows: Uows, clock: Clock) -> Callable[[str], WorkQueue]:
    return lambda name: WorkQueue(uows, name, defaults=DEFAULTS, clock=clock)


async def take(queue: WorkQueue, source: TaskSource = DISCOGS) -> Lease:
    lease = await queue.claim(source)
    assert lease is not None
    return lease


async def end(queue: WorkQueue, lease: Lease, outcome: Outcome = DONE) -> Job:
    return await queue.settle(lease, outcome, done=1, total=1, requests=1)


# -- What is written can be read back -------------------------------------------------------------


async def test_a_job_survives_the_round_trip(manage: ManageJobsUseCase) -> None:
    subject = Subject("p" * 22, "Mix 🎵", "https://x", "not stored")
    options: dict[TaskSource, dict[str, OptionValue]] = {
        SPOTIFY: {"include_groups": ("album",), "full_tracks": True}
    }
    request = JobRequest(
        Goal.playlist, (SPOTIFY,), "mix", {SPOTIFY: subject}, Depth.releases, options
    )

    job = await manage.create(request, repeat=Repeat.month, estimated_requests={SPOTIFY: 9})

    assert job == await manage.show(job.id)
    assert job.request.subjects[SPOTIFY] == replace(subject, detail="")
    assert job.request.options[SPOTIFY]["include_groups"] == ("album",)
    assert (job.repeat, job.repeat_anchor, job.created_at) == (Repeat.month, NOW, NOW)
    scan, deepen = job.steps
    assert (scan.sequence, deepen.sequence, deepen.estimated_requests) == (0, 1, 9)
    assert (scan.id, deepen.params["playlist_id"]) != (None, None)
    (event,) = await manage.events()
    assert (event.kind, event.at) == (EventKind.created, NOW)
    assert await manage.events(after_id=event.id or 0) == []


async def test_a_job_goes_through_its_life(
    manage: ManageJobsUseCase, worker: Callable[[str], WorkQueue], clock: Clock, uows: Uows
) -> None:
    queue = worker("w")
    job = await manage.create(artist_job(SPOTIFY, DISCOGS), repeat=Repeat.week)
    spotify = await take(queue, SPOTIFY)
    assert await queue.heartbeat(spotify, done=2, total=7, requests=5) is None
    clock.pass_(hours=1)
    until = clock.now + timedelta(hours=3)
    quota = Outcome(Result.quota, "spent", until)
    held = await queue.settle(spotify, quota, done=3, total=7, requests=1)
    assert held.steps[0].wait_reason is WaitReason.quota
    assert (held.steps[0].requests, held.state) == (6, JobState.queued)
    await end(queue, await take(queue))
    assert (await manage.show(job.id)).state is JobState.waiting
    assert await queue.claim(SPOTIFY) is None
    clock.now = until

    over = await end(queue, await take(queue, SPOTIFY))

    assert over == await manage.show(job.id)
    assert (over.state, over.next_run_at) == (JobState.succeeded, NOW + timedelta(days=7))
    assert await manage.queue() == []
    assert await manage.finished() == ([over], 1)
    async with uows() as uow:
        hours = await uow.usage.by_hour(SPOTIFY, NOW - timedelta(days=1))
        assert sorted(hours.values()) == [1, 1, 5]
        assert await uow.usage.by_hour(SPOTIFY, NOW - timedelta(days=1), large=True) == {}
        assert await uow.usage.by_hour(SPOTIFY, clock.now) == {}
        task_id = over.steps[0].task_id
        assert task_id is not None
        task = await uow.tasks.get_task(task_id)
        assert task is not None
        assert task.status is TaskStatus.partial


async def test_settings_are_replaced_and_empty_ones_kept(
    manage: ManageJobsUseCase, uows: Uows
) -> None:
    changes = {"spotify_daily_ceiling": None, "stale_after_days": 7}
    changed = await manage.change_settings(changes)

    assert changed == ScanSettings(spotify_daily_ceiling=None, stale_after_days=7)
    assert await manage.settings() == changed
    await manage.change_settings({"stale_after_days": 30})
    async with uows() as uow:
        assert await uow.settings.read() == {"spotify_daily_ceiling": None}
    await manage.change_settings({"spotify_daily_ceiling": 3000})
    assert await manage.settings() == ScanSettings()


async def test_a_step_is_run_by_resuming_its_task(
    manage: ManageJobsUseCase,
    worker: Callable[[str], WorkQueue],
    uow_factory: UnitOfWorkFactory,
    session_factory: Factory,
) -> None:
    """As a worker does it, slice by slice; what is stored is not fetched again."""
    listed = tuple(ListedRelease(n, role="Main") for n in (1, 2))
    gateway = FakeDiscogsGateway(
        artists={42: DiscogsArtist(42, "Burial")},
        artist_pages={42: [ListingPage(1, 1, releases=listed)]},
        releases={n: DiscogsRelease(n, f"No. {n}") for n in (1, 2)},
    )
    queue = worker("w")

    async def run_slice(max_requests: int) -> Job:
        lease = await take(queue)
        spec = await prepare_resume(uow_factory, lease.task.id, True, DEFAULTS)
        assert isinstance(spec, DiscogsResumeSpec)
        gateway.calls.clear()
        progress = RecordingProgress()
        report = await ScrapeDiscogsUseCase(
            gateway,
            lambda task_id=None: SqlAlchemyDiscogsUnitOfWork(session_factory, task_id=task_id),
            stop=StopController(RunLimits(max_requests=max_requests), meter=gateway),
            release_batch=1,
            progress=progress,
        ).execute(spec.request, existing_task=spec.task)
        done = sum(step for kind, step in progress.calls if kind == "advance")
        outcome = DONE if report.status is TaskStatus.succeeded else UNFINISHED
        return await queue.settle(lease, outcome, done=done, total=2, requests=report.requests)

    await manage.create(artist_job())
    first = await run_slice(3)
    assert (first.state, first.steps[0].done) == (JobState.queued, 1)
    over = await run_slice(100)
    assert gateway.calls == ["release:2"]
    assert (over.state, over.steps[0].done, over.steps[0].requests) == (JobState.succeeded, 2, 4)
    assert over.steps[0].counters["releases_fetched"] == 2

    await manage.run_again(over.id)
    assert (await run_slice(100)).state is JobState.succeeded
    assert gateway.calls == ["artist_page:42:1"]


# -- The order of the queue -----------------------------------------------------------------------


async def test_steps_are_taken_in_the_order_of_the_queue(
    manage: ManageJobsUseCase, worker: Callable[[str], WorkQueue], clock: Clock
) -> None:
    queue = worker("w")
    jobs = {}
    for name, price in {"big": 9000, "old": 1, "new": 1, "last": 1, "first": 9000}.items():
        clock.pass_(minutes=1)
        job = await manage.create(artist_job(name=name), estimated_requests={DISCOGS: price})
        jobs[name] = job.id
    await manage.move(jobs["first"], jobs["old"])
    await manage.move(jobs["last"], None)

    shown = [job.request.query for job in await manage.queue()]
    taken = []
    while lease := await queue.claim(DISCOGS):
        taken.append((await end(queue, lease)).request.query)

    assert taken == shown == ["first", "old", "new", "big", "last"]


async def test_a_step_waits_for_those_before_it_and_a_source_for_its_running_one(
    manage: ManageJobsUseCase, worker: Callable[[str], WorkQueue]
) -> None:
    queue = worker("w")
    saved = await manage.create(SAVED)
    scan = await take(queue, SPOTIFY)
    assert await queue.claim(SPOTIFY) is None
    await manage.pause(saved.id)
    assert await queue.heartbeat(scan, done=0, total=None, requests=0) is StopRequest.pause
    paused = await end(queue, scan, UNFINISHED)
    assert paused.state is JobState.paused
    assert await queue.claim(SPOTIFY) is None
    await manage.go_on(saved.id)
    await end(queue, await take(queue, SPOTIFY), Outcome(Result.failed, "no"))
    assert await queue.claim(SPOTIFY) is None
    assert (await manage.show(saved.id)).state is JobState.failed


async def test_the_ceiling_holds_large_steps_and_a_new_one_releases_them(
    manage: ManageJobsUseCase, worker: Callable[[str], WorkQueue], uows: Uows
) -> None:
    queue = worker("w")
    async with uows() as uow:
        await uow.usage.add(DISCOGS, hour_of(NOW), large=True, requests=60)
        await uow.usage.add(DISCOGS, hour_of(NOW), large=True, requests=40)
        await uow.commit()
    await manage.change_settings({"discogs_daily_ceiling": 100})
    big = await manage.create(artist_job(), estimated_requests={DISCOGS: 9000})

    assert await queue.claim(DISCOGS) is None
    (held,) = (await manage.show(big.id)).steps
    assert held.not_before == hour_of(NOW) + timedelta(hours=25)
    await manage.change_settings({"discogs_daily_ceiling": 1000})
    assert (await take(queue)).step.job_id == big.id


# -- Several at once ------------------------------------------------------------------------------


async def test_workers_that_claim_at_once_never_share_a_source(
    manage: ManageJobsUseCase, worker: Callable[[str], WorkQueue]
) -> None:
    for _ in range(4):
        await manage.create(artist_job(SPOTIFY, DISCOGS, BANDCAMP))
    for _ in range(4):
        claims = await asyncio.gather(
            *(
                worker(f"w{n}").claim(source)
                for source in (SPOTIFY, DISCOGS, BANDCAMP)
                for n in range(4)
            )
        )
        leases = [lease for lease in claims if lease is not None]
        assert sorted(lease.step.source for lease in leases) == [BANDCAMP, DISCOGS, SPOTIFY]
        for lease in leases:
            await end(worker("w"), lease)
    assert (await manage.finished())[1] == 4


async def test_a_second_running_step_of_a_source_is_refused_by_the_database(
    manage: ManageJobsUseCase, uows: Uows
) -> None:
    for _ in range(2):
        await manage.create(artist_job())
    async with uows() as first, uows() as second:
        one = await first.jobs.lock_next_step(DISCOGS, NOW)
        other = await second.jobs.lock_next_step(DISCOGS, NOW)  # passes over the locked one
        assert one is not None
        assert other is not None
        assert one.id != other.id
        await first.jobs.save_step(claim(one, "w1", NOW))
        await first.commit()
        with pytest.raises(SourceBusyError):
            await second.jobs.save_step(claim(other, "w2", NOW))


async def test_a_pause_that_meets_a_claim_reaches_the_step(
    manage: ManageJobsUseCase, uows: Uows
) -> None:
    job = await manage.create(artist_job())
    async with uows() as uow:
        step = await uow.jobs.lock_next_step(DISCOGS, NOW)
        assert step is not None
        pausing = asyncio.create_task(manage.pause(job.id))
        await asyncio.sleep(0.2)
        assert not pausing.done()
        await uow.jobs.save_step(claim(step, "w", NOW))
        await uow.commit()
    paused = await pausing

    assert paused.state is JobState.running
    assert paused.steps[0].stop_request is StopRequest.pause


async def test_an_event_can_be_written_while_the_job_is_locked(
    manage: ManageJobsUseCase, worker: Callable[[str], WorkQueue], uows: Uows
) -> None:
    """A claim does so without the lock of the job, and must not wait for it."""
    job = await manage.create(SAVED)
    other = await manage.create(artist_job(DISCOGS))
    async with uows() as uow:
        assert await uow.jobs.get(job.id, lock=True)
        assert await asyncio.wait_for(worker("w").claim(SPOTIFY), 5) is None
        async with asyncio.timeout(5):
            assert (await take(worker("w"))).step.job_id == other.id


async def test_a_lost_step_is_taken_back_once_and_goes_on_with_its_task(
    manage: ManageJobsUseCase, worker: Callable[[str], WorkQueue], clock: Clock
) -> None:
    job = await manage.create(artist_job())
    dead = await take(worker("dead"))
    clock.now += LEASE + timedelta(seconds=1)

    taken = await asyncio.gather(*(worker(f"w{n}").recover() for n in range(3)))

    assert sorted(taken) == [0, 0, 1]
    for report in (
        worker("dead").heartbeat(dead, done=1, total=1, requests=1),
        end(worker("dead"), dead),
    ):
        with pytest.raises(LeaseLostError):
            await report
    clock.pass_(minutes=1)
    alive = await take(worker("alive"))
    assert (alive.task.id, alive.step.job_id) == (dead.task.id, job.id)


async def test_a_due_repeat_is_started_once_by_several_workers(
    manage: ManageJobsUseCase, worker: Callable[[str], WorkQueue], clock: Clock
) -> None:
    first = await manage.create(artist_job(), repeat=Repeat.day)
    await end(worker("w"), await take(worker("w")))
    clock.pass_(days=3)

    started = await asyncio.gather(*(worker(f"w{n}").start_due() for n in range(3)))

    (second,) = [job for jobs in started for job in jobs]
    assert (second.repeat_of, second.repeat) == (first.id, Repeat.day)
    assert [job.id for job in await manage.repeats()] == [second.id]
    assert (await manage.repeat(first.id, None)).id == second.id
    await manage.cancel(second.id)
    clock.pass_(days=3)
    assert await worker("w").start_due() == []


# -- Catalog builds -------------------------------------------------------------------------------


async def test_one_of_many_workers_takes_the_build(uows: Uows, clock: Clock) -> None:
    catalog = FakeCatalogState()
    queues = [BuildQueue(uows, catalog.uows, name, clock=clock) for name in "abcdefgh"]
    user = CatalogBuildsUseCase(uows, catalog.uows, clock=clock)
    assert (await user.show()).requested_at is None
    assert (await user.request()).requested_at == NOW

    claims = await asyncio.gather(*(queue.claim(unasked=True) for queue in queues))

    ((queue, owner),) = [(q, o) for q, o in zip(queues, claims, strict=True) if o]
    clock.pass_(minutes=1)
    await queue.heartbeat(owner)
    assert (await user.show()).running_since == NOW
    await queue.finish(owner, "it broke")
    shown = await user.show()
    assert (shown.running_since, shown.requested_at) == (None, None)
    assert (shown.finished_at, shown.error) == (clock.now, "it broke")


async def test_the_queue_has_work_while_a_step_runs_or_may_run(
    manage: ManageJobsUseCase, worker: Callable[[str], WorkQueue], uows: Uows, clock: Clock
) -> None:
    async def has_work() -> bool:
        async with uows() as uow:
            return await uow.jobs.has_work(clock.now)

    queue = worker("w")
    assert not await has_work()
    await manage.create(artist_job())
    assert await has_work()
    lease = await take(queue)
    assert await has_work()
    until = clock.now + timedelta(hours=1)
    await end(queue, lease, Outcome(Result.quota, "spent", until))
    assert not await has_work()
    clock.now = until
    assert await has_work()
    await end(queue, await take(queue))
    assert not await has_work()


# -- What the database itself refuses -------------------------------------------------------------


async def test_failures_and_usage_are_summed_up_for_the_overview(
    manage: ManageJobsUseCase, worker: Callable[[str], WorkQueue], uows: Uows
) -> None:
    failed = await manage.create(artist_job())
    await end(worker("w"), await take(worker("w")), Outcome(Result.failed, "no"))
    cancelled = await manage.create(artist_job())
    await manage.cancel(cancelled.id)
    async with uows() as uow:
        await uow.usage.add(SPOTIFY, NOW.replace(minute=0), large=True, requests=2)
        await uow.commit()

    async with uows() as uow:
        assert [job.id for job in await uow.jobs.failed(NOW, limit=5)] == [failed.id]
        assert await uow.jobs.failed(NOW + timedelta(seconds=1), limit=5) == []
        totals = await uow.usage.totals(NOW - timedelta(days=1))

    assert totals == {(DISCOGS, False): 1, (SPOTIFY, True): 2}


@pytest.mark.parametrize(
    ("change", "constraint"),
    [
        ("UPDATE ops.job_steps SET state = 'running', heartbeat_at = now()", "lease_owner"),
        ("UPDATE ops.job_steps SET state = 'running', lease_owner = 'w'", "heartbeat_at"),
        ("UPDATE ops.job_steps SET state = 'waiting'", "not_before"),
        ("UPDATE ops.job_steps SET state = 'lost'", "state"),
        ("UPDATE ops.job_steps SET kind = 'deepen'", "source_kind"),
        ("UPDATE ops.jobs SET goal = 'none'", "goal"),
        ("UPDATE ops.jobs SET repeat_every = 'week'", "repeat_anchor"),
        ("UPDATE ops.jobs SET next_run_at = now()", "next_run_at"),
        ("INSERT INTO ops.request_usage VALUES ('catalog', now(), true, 1)", "source"),
    ],
)
async def test_rows_that_make_no_sense_are_refused(
    manage: ManageJobsUseCase, session: AsyncSession, change: str, constraint: str
) -> None:
    await manage.create(artist_job())
    with pytest.raises(IntegrityError, match=constraint):
        await session.execute(text(change))


async def test_a_task_may_go_and_a_job_takes_its_rows_along(
    manage: ManageJobsUseCase, worker: Callable[[str], WorkQueue], session: AsyncSession
) -> None:
    job = await manage.create(artist_job())
    lease = await take(worker("w"))
    await end(worker("w"), lease)

    await session.execute(text("DELETE FROM ops.tasks"))
    await session.commit()
    assert (await manage.show(job.id)).steps[0].task_id is None
    await session.execute(text("DELETE FROM ops.jobs"))
    left = "SELECT (SELECT count(*) FROM ops.job_steps) + (SELECT count(*) FROM ops.job_events)"
    assert await session.scalar(text(left)) == 0


@pytest.fixture
async def app_role(engine: AsyncEngine, migrated_database: str) -> AsyncIterator[Factory]:
    """Sessions of a role that may only read and write rows, as the server has."""
    role = "jobs_test_app"
    async with engine.begin() as connection:
        for statement in (
            f"DROP ROLE IF EXISTS {role}",
            f"CREATE ROLE {role}",
            f"GRANT USAGE ON SCHEMA ops TO {role}",
            f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA ops TO {role}",
            f"GRANT USAGE ON ALL SEQUENCES IN SCHEMA ops TO {role}",
            # A repeat asks what the user has hidden, by the keys the catalog links.
            f"GRANT USAGE ON SCHEMA catalog, curation TO {role}",
            f"GRANT SELECT ON ALL TABLES IN SCHEMA catalog, curation TO {role}",
        ):
            await connection.execute(text(statement))
    limited = create_async_engine(
        migrated_database, connect_args={"server_settings": {"role": role}}
    )
    try:
        yield create_session_factory(limited)
    finally:
        await limited.dispose()
        async with engine.begin() as connection:
            await connection.execute(text(f"DROP OWNED BY {role}"))
            await connection.execute(text(f"DROP ROLE {role}"))


async def test_reading_and_writing_rows_is_all_the_queue_needs(
    session_factory: Factory, app_role: Factory, clock: Clock
) -> None:
    assert session_factory  # empties the tables
    async with app_role() as limited:
        for forbidden in ("TRUNCATE ops.jobs CASCADE", "CREATE TABLE ops.mine ()"):
            with pytest.raises(ProgrammingError, match="permission denied"):
                await limited.execute(text(forbidden))
            await limited.rollback()

    def uows() -> SqlAlchemyJobUnitOfWork:
        return SqlAlchemyJobUnitOfWork(app_role)

    manage = ManageJobsUseCase(uows, defaults=DEFAULTS, clock=clock)
    queue = WorkQueue(uows, "w", defaults=DEFAULTS, clock=clock)
    job = await manage.create(artist_job(), repeat=Repeat.day)
    await manage.change_settings({"slice_requests": 10})
    await manage.change_settings({"slice_requests": 200})
    await manage.move(job.id, None)
    lease = await take(queue)
    await queue.heartbeat(lease, done=1, total=1, requests=1)
    assert await queue.recover() == 0
    await end(queue, lease)
    clock.pass_(days=1)
    assert len(await queue.start_due()) == 1


async def test_an_unknown_job_is_none(uows: Uows) -> None:
    async with uows() as uow:
        assert await uow.jobs.get(UUID(int=0)) is None
        assert await uow.jobs.last_of_series(uuid4()) is None
