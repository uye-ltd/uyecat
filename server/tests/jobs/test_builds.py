"""When a catalog build starts, and what is remembered of it."""

from collections.abc import Callable
from datetime import timedelta

import pytest

from tests.jobs.fakes import (
    DISCOGS,
    NOW,
    Clock,
    FakeCatalogState,
    FakeJobDatabase,
    artist_job,
)
from uyemanager.app.build_catalog import (
    RULES_VERSION,
    BuildReason,
    BuildStatus,
)
from uyemanager.domain.catalog import (
    BuildState,
)
from uyemanager.jobs.build_queue import (
    BuildQueue,
    CatalogBuildsUseCase,
)
from uyemanager.jobs.builds import (
    PAUSE,
    BuildRecord,
    is_time,
)
from uyemanager.jobs.errors import (
    WORKER_LOST,
)
from uyemanager.jobs.manage import (
    ManageJobsUseCase,
)
from uyemanager.jobs.models import (
    LeaseLostError,
)
from uyemanager.jobs.transitions import (
    Outcome,
    Result,
)
from uyemanager.jobs.work_queue import (
    LEASE,
    WorkQueue,
)

BUILT = BuildState(RULES_VERSION, NOW - timedelta(hours=1))
BEHIND = BuildState(RULES_VERSION, NOW - timedelta(hours=1), frozenset({"discogs"}))


@pytest.fixture
def builds(
    database: FakeJobDatabase, catalog: FakeCatalogState, clock: Clock
) -> CatalogBuildsUseCase:
    return CatalogBuildsUseCase(database, catalog.uows, clock=clock)


@pytest.fixture
def worker(
    database: FakeJobDatabase, catalog: FakeCatalogState, clock: Clock
) -> Callable[[str], BuildQueue]:
    return lambda name: BuildQueue(database, catalog.uows, name, clock=clock)


@pytest.fixture
def build_queue(worker: Callable[[str], BuildQueue]) -> BuildQueue:
    return worker("w")


async def take(queue: BuildQueue, *, unasked: bool = True) -> str:
    owner = await queue.claim(unasked=unasked)
    assert owner is not None
    return owner


@pytest.mark.parametrize(
    ("status", "busy", "expected"),
    [
        (BuildStatus((), NOW - timedelta(days=9)), False, False),
        (BuildStatus((BuildReason.sources,), NOW), False, True),
        (BuildStatus((BuildReason.sources,), NOW - timedelta(hours=11)), True, False),
        (BuildStatus((BuildReason.sources,), NOW - timedelta(hours=12)), True, True),
        (BuildStatus((BuildReason.first,)), True, True),
    ],
)
def test_a_build_waits_for_the_queue_but_not_for_ever(
    status: BuildStatus, busy: bool, expected: bool
) -> None:
    max_age = timedelta(hours=12)

    assert is_time(BuildRecord(), status, busy=busy, max_age=max_age, now=NOW) is expected


def test_the_pause_grows_with_every_failure_up_to_a_day() -> None:
    def pause(failures: int) -> timedelta:
        next_at = BuildRecord(finished_at=NOW, failures=failures).next_at
        assert next_at is not None
        return next_at - NOW

    assert [pause(n) / PAUSE for n in range(4)] == [1, 2, 4, 8]
    assert timedelta(hours=12) < pause(7) == pause(10_000) < timedelta(days=1)


async def test_a_build_begins_once_the_queue_is_empty(
    build_queue: BuildQueue,
    catalog: FakeCatalogState,
    manage: ManageJobsUseCase,
    queue: WorkQueue,
) -> None:
    catalog.now = BEHIND
    await manage.create(artist_job())
    assert await build_queue.claim(unasked=True) is None
    lease = await queue.claim(DISCOGS)
    assert lease is not None
    assert await build_queue.claim(unasked=True) is None
    await queue.settle(lease, Outcome(Result.succeeded), done=1, total=1, requests=1)

    assert await build_queue.claim(unasked=False) is None
    assert await build_queue.claim(unasked=True) is not None


async def test_only_one_worker_builds(
    worker: Callable[[str], BuildQueue], builds: CatalogBuildsUseCase, clock: Clock
) -> None:
    first, second = worker("a"), worker("b")
    owner = await take(first)
    assert await second.claim(unasked=True) is None
    clock.pass_(minutes=1)
    await first.heartbeat(owner)
    clock.now += LEASE

    assert await second.claim(unasked=True) is None
    assert (await builds.show()).running_since == NOW


async def test_a_request_is_met_at_once(
    build_queue: BuildQueue,
    builds: CatalogBuildsUseCase,
    catalog: FakeCatalogState,
    manage: ManageJobsUseCase,
    clock: Clock,
) -> None:
    catalog.now = BEHIND
    await manage.create(artist_job())

    asked = await builds.request()

    assert (asked.requested_at, asked.running_since) == (NOW, None)
    assert (asked.due, asked.reasons, asked.built_at) == (
        True,
        (BuildReason.sources,),
        BEHIND.built_at,
    )
    owner = await take(build_queue, unasked=False)
    clock.pass_(minutes=1)
    await build_queue.finish(owner)
    catalog.now = BUILT
    shown = await builds.show()
    assert (shown.requested_at, shown.running_since, shown.error) == (None, None, None)
    assert (shown.finished_at, shown.next_at) == (clock.now, clock.now + PAUSE)
    assert not shown.due


async def test_a_request_during_a_build_asks_for_another(
    build_queue: BuildQueue, builds: CatalogBuildsUseCase, clock: Clock
) -> None:
    owner = await take(build_queue)
    clock.pass_(minutes=1)
    asked = (await builds.request()).requested_at
    await build_queue.finish(owner)

    assert (await builds.show()).requested_at == asked
    assert await build_queue.claim(unasked=False) is not None


async def test_a_failed_build_is_not_tried_again_at_once(
    build_queue: BuildQueue, builds: CatalogBuildsUseCase, clock: Clock
) -> None:
    await builds.request()
    await build_queue.finish(await take(build_queue), "it broke")

    shown = await builds.show()
    assert (shown.error, shown.requested_at) == ("it broke", None)
    assert shown.next_at == NOW + 2 * PAUSE
    clock.now += PAUSE
    assert await build_queue.claim(unasked=True) is None
    # The user need not wait.
    await builds.request()
    await build_queue.finish(await take(build_queue, unasked=False), "again")
    assert (await builds.show()).next_at == clock.now + 4 * PAUSE
    clock.now += 4 * PAUSE
    await build_queue.finish(await take(build_queue))
    shown = await builds.show()
    assert (shown.error, shown.next_at) == (None, clock.now + PAUSE)


async def test_a_stopped_build_is_left_to_the_next_worker(
    worker: Callable[[str], BuildQueue], builds: CatalogBuildsUseCase
) -> None:
    await builds.request()
    owner = await take(worker("a"))
    await worker("a").give_back(owner)

    assert (await builds.show()).requested_at == NOW
    assert await worker("b").claim(unasked=False) is not None


async def test_a_build_of_a_lost_worker_counts_as_failed(
    worker: Callable[[str], BuildQueue], builds: CatalogBuildsUseCase, clock: Clock
) -> None:
    lost, other = worker("a"), worker("b")
    owner = await take(lost)
    clock.now += LEASE + timedelta(seconds=1)

    assert await other.claim(unasked=True) is None

    shown = await builds.show()
    assert (shown.error, shown.running_since) == (WORKER_LOST, None)
    for change in (lost.heartbeat, lost.finish, lost.give_back):
        with pytest.raises(LeaseLostError):
            await change(owner)
