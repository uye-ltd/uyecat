"""The task journal of Discogs, Bandcamp and the catalog: what a run leaves in `ops.tasks`."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, insert, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.app.fakes_bandcamp import (
    ACCOUNT_URL,
    ALBUM,
    BAND_ID,
    LABEL_ID,
    FakeBandcamp,
    release_url,
)
from tests.app.fakes_discogs import (
    FakeDiscogsGateway,
)
from tests.db import (
    test_scrape_bandcamp as bandcamp_case,
)
from tests.db import (
    test_scrape_discogs as discogs_case,
)
from uyecat.app.dto import (
    ScrapeRequest,
)
from uyecat.app.scrape_bandcamp import (
    BandcampAccountRequest,
    BandcampArtistRequest,
    BandcampLabelRequest,
    BandcampReleaseRequest,
    BandcampReport,
    ScrapeBandcampUseCase,
)
from uyecat.app.scrape_discogs import (
    DiscogsReport,
    DiscogsRequest,
    ScrapeDiscogsUseCase,
)
from uyecat.app.stop import (
    NO_LIMITS,
    RunLimits,
    StopController,
    StopReason,
)
from uyecat.app.tasks import (
    RESTARTED,
)
from uyecat.domain.discogs import (
    DiscogsEntityType,
    DiscogsTarget,
)
from uyecat.domain.errors import (
    BandcampBlockedError,
    BandcampError,
    CatalogBuildError,
    CatalogBusyError,
    QuotaExhaustedError,
    ScraperError,
)
from uyecat.domain.models import (
    DeepScope,
    ScrapeTask,
    SourceEntityLink,
    TaskEntityRole,
    TaskKind,
    TaskListFilter,
    TaskSource,
    TaskStatus,
)
from uyecat_tests.factories import (
    make_artist,
    make_task,
)
from uyemanager.app.build_catalog import (
    BuildCatalogUseCase,
)
from uyemanager.app.resume import (
    BandcampResumeSpec,
    DiscogsResumeSpec,
    prepare_resume,
)
from uyemanager.domain.catalog import (
    CatalogContent,
)
from uyemanager.infra.db.bandcamp.models import (
    BandcampTaskEntityRow,
)
from uyemanager.infra.db.bandcamp.uow import (
    SqlAlchemyBandcampUnitOfWork,
)
from uyemanager.infra.db.catalog.repository import (
    SqlAlchemyCatalogStore,
)
from uyemanager.infra.db.catalog.uow import (
    SqlAlchemyCatalogUnitOfWork,
)
from uyemanager.infra.db.discogs.models import (
    DiscogsReleaseRow,
    DiscogsTaskEntityRow,
)
from uyemanager.infra.db.discogs.repository import (
    SqlAlchemyDiscogsRepository,
)
from uyemanager.infra.db.discogs.uow import (
    SqlAlchemyDiscogsUnitOfWork,
)
from uyemanager.infra.db.models import (
    TaskEntityRow,
    TaskRow,
)
from uyemanager.infra.db.repository_set import (
    SqlAlchemyRepositories,
)
from uyemanager.infra.db.source_provenance import (
    SqlSourceProvenance,
)
from uyemanager.infra.db.uow import (
    SqlAlchemyUnitOfWork,
)

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

Factory = async_sessionmaker[AsyncSession]
ARTIST = DiscogsRequest(DiscogsTarget.artist, discogs_case.ARTIST)
ACCOUNT = BandcampAccountRequest(ACCOUNT_URL)


@pytest.fixture
def gateway() -> FakeDiscogsGateway:
    return discogs_case.build_gateway()


@pytest.fixture
def world() -> FakeBandcamp:
    return bandcamp_case.build_world()


async def discogs(
    factory: Factory,
    gateway: FakeDiscogsGateway,
    request: DiscogsRequest = ARTIST,
    *,
    limits: RunLimits = NO_LIMITS,
    task: ScrapeTask | None = None,
) -> DiscogsReport:
    stop = StopController(limits, meter=discogs_case.RunMeter(gateway))
    use_case = ScrapeDiscogsUseCase(
        gateway,
        lambda task_id=None: SqlAlchemyDiscogsUnitOfWork(factory, task_id=task_id),
        stop=stop,
        release_batch=2,
    )
    return await use_case.execute(request, existing_task=task)


async def bandcamp(
    factory: Factory,
    world: FakeBandcamp,
    request: (
        BandcampAccountRequest
        | BandcampReleaseRequest
        | BandcampArtistRequest
        | BandcampLabelRequest
    ) = ACCOUNT,
    *,
    limits: RunLimits = NO_LIMITS,
    task: ScrapeTask | None = None,
    fetcher: Any = None,  # noqa: ANN401
) -> BandcampReport:
    stop = StopController(limits, meter=bandcamp_case.RunMeter(world))
    use_case = ScrapeBandcampUseCase(
        fetcher or world,
        world,
        lambda task_id=None: SqlAlchemyBandcampUnitOfWork(factory, task_id=task_id),
        stop=stop,
        release_batch=2,
    )
    if isinstance(request, BandcampReleaseRequest):
        return await use_case.execute_release(request, existing_task=task)
    if isinstance(request, BandcampArtistRequest):
        return await use_case.execute_artist(request, existing_task=task)
    if isinstance(request, BandcampLabelRequest):
        return await use_case.execute_label(request, existing_task=task)
    return await use_case.execute_account(request, existing_task=task)


async def tasks(factory: Factory) -> list[ScrapeTask]:
    """Every stored task, oldest first."""
    async with factory() as session:
        found, total = await SqlAlchemyRepositories(session).tasks.list_tasks(
            TaskListFilter(), limit=100, offset=0
        )
    assert len(found) == total
    return found[::-1]


async def only_task(factory: Factory) -> ScrapeTask:
    (task,) = await tasks(factory)
    return task


async def roles(factory: Factory, model: type[Any], task_id: UUID) -> dict[str, dict[int, str]]:
    async with factory() as session:
        rows = (await session.scalars(select(model).where(model.task_id == task_id))).all()
    found: dict[str, dict[int, str]] = {}
    for row in rows:
        found.setdefault(row.entity_type, {})[row.entity_id] = row.role
    return found


DISCOGS_ROLES = {
    "artist": {1: "target"},
    "release": {10: "member", 12: "member", 20: "member", 21: "member", 22: "member"},
    "master": {12: "discovered", 14: "discovered"},
}
DISCOGS_COUNTERS = {
    "entity_fetched": 1,
    "listing_pages": 2,
    "masters_listed": 2,
    "items_skipped_by_role": 2,
    "version_pages": 2,
    "masters_gone": 1,
    "masters_expanded": 1,
    "releases_listed": 6,
    "releases_fetched": 4,
    "releases_gone": 1,
    "requests": 11,
}


async def test_a_discogs_run_is_a_task_with_links_and_no_content(
    session_factory: Factory, gateway: FakeDiscogsGateway
) -> None:
    report = await discogs(session_factory, gateway)

    task = await only_task(session_factory)
    assert report.task_id == task.id
    assert (task.source, task.kind, task.target) == (
        TaskSource.discogs,
        TaskKind.artist_catalog,
        "1",
    )
    assert task.status is TaskStatus.succeeded
    assert task.finished_at is not None
    assert task.error is None
    assert task.params == {
        "force": False,
        "refresh": False,
        "all_roles": False,
        "store_raw_payloads": True,
    }
    assert task.counters == task.attempt_counters == DISCOGS_COUNTERS
    assert report.counters | {"requests": report.requests} == DISCOGS_COUNTERS
    assert await roles(session_factory, DiscogsTaskEntityRow, task.id) == DISCOGS_ROLES


async def test_a_discogs_label_is_the_target_though_its_releases_name_it(
    session_factory: Factory, gateway: FakeDiscogsGateway
) -> None:
    report = await discogs(session_factory, gateway, DiscogsRequest(DiscogsTarget.label, 7))

    assert report.task_id is not None
    task = await only_task(session_factory)
    assert (task.kind, task.target) == (TaskKind.label, "7")
    assert await roles(session_factory, DiscogsTaskEntityRow, task.id) == {
        "label": {7: "target"},
        "artist": {1: "discovered"},
        "release": {30: "member", 31: "member", 32: "member"},
    }


async def test_a_finished_discogs_rerun_is_a_new_task_with_zero_requests(
    session_factory: Factory, gateway: FakeDiscogsGateway
) -> None:
    await discogs(session_factory, gateway)
    await discogs(session_factory, gateway)

    first, second = await tasks(session_factory)
    assert first.counters == DISCOGS_COUNTERS
    assert second.status is TaskStatus.succeeded
    assert second.counters == {"requests": 0}
    assert await roles(session_factory, DiscogsTaskEntityRow, first.id) == DISCOGS_ROLES
    assert await roles(session_factory, DiscogsTaskEntityRow, second.id) == {
        "artist": {1: "target"}
    }


@pytest.mark.parametrize("force", [False, True])
@pytest.mark.parametrize("budget", [1, 2, 3, 5, 7])
async def test_discogs_continues_in_the_same_task_and_counts_nothing_twice(
    session_factory: Factory, gateway: FakeDiscogsGateway, budget: int, force: bool
) -> None:
    """Each attempt goes through the stored parameters, the way `task resume` does it."""
    earlier = 0
    if force:
        await discogs(session_factory, gateway)
        earlier = 1
    request = DiscogsRequest(DiscogsTarget.artist, 1, force=force)
    limits = RunLimits(max_requests=budget)
    report = await discogs(session_factory, gateway, request, limits=limits)
    attempts = 1
    while report.status is TaskStatus.partial:
        assert report.task_id is not None
        stored = (await tasks(session_factory))[-1]
        assert stored.status is TaskStatus.partial
        assert stored.attempt_counters["requests"] == report.requests
        spec = await prepare_resume(
            lambda _=None: SqlAlchemyUnitOfWork(session_factory),
            report.task_id,
            False,
            ScrapeRequest(reference=""),
        )
        assert isinstance(spec, DiscogsResumeSpec)
        report = await discogs(
            session_factory, gateway, spec.request, limits=limits, task=spec.task
        )
        attempts += 1
        assert attempts < 50

    assert report.status is TaskStatus.succeeded
    assert attempts > 1
    found = await tasks(session_factory)
    assert len(found) == earlier + 1
    expected = dict(DISCOGS_COUNTERS)
    if force:
        expected[RESTARTED] = 1
    assert found[-1].counters == expected
    assert found[-1].error is None
    assert await roles(session_factory, DiscogsTaskEntityRow, found[-1].id) == DISCOGS_ROLES


async def test_a_discogs_run_that_missed_a_release_says_so_and_resumes(
    session_factory: Factory, gateway: FakeDiscogsGateway
) -> None:
    gateway.failures["release:22"] = ScraperError("boom")
    await discogs(session_factory, gateway)
    failed = await only_task(session_factory)
    assert failed.status is TaskStatus.partial
    assert failed.error == "releases not fetched: 1; the next run tries them again"
    assert failed.counters["releases_fetched"] == 3
    gateway.failures.clear()

    report = await discogs(session_factory, gateway, task=failed)

    task = await only_task(session_factory)
    assert task.id == failed.id == report.task_id
    assert (task.status, task.error) == (TaskStatus.succeeded, None)
    # The failed request was spent too.
    assert task.counters == DISCOGS_COUNTERS | {"requests": 12}
    assert task.attempt_counters == {"releases_fetched": 1, "requests": 1}
    assert report.attempt_counters == {"releases_fetched": 1}


async def test_a_spent_allowance_leaves_a_partial_task(
    session_factory: Factory, gateway: FakeDiscogsGateway
) -> None:
    gateway.failures["release:20"] = QuotaExhaustedError("spent")

    await discogs(session_factory, gateway)

    task = await only_task(session_factory)
    assert (task.status, task.error) == (TaskStatus.partial, "spent")


async def test_ctrl_c_before_the_first_request_is_a_partial_task(
    session_factory: Factory, gateway: FakeDiscogsGateway
) -> None:
    stop = StopController()
    stop.request(StopReason.interrupted)
    use_case = ScrapeDiscogsUseCase(
        gateway,
        lambda task_id=None: SqlAlchemyDiscogsUnitOfWork(session_factory, task_id=task_id),
        stop=stop,
    )

    await use_case.execute(ARTIST)

    assert (await only_task(session_factory)).status is TaskStatus.partial
    assert gateway.calls == []


async def test_an_unexpected_error_closes_the_task_without_quoting_itself(
    session_factory: Factory, gateway: FakeDiscogsGateway
) -> None:
    """Its text may hold SQL parameters, and so a Discogs title, or a request header."""
    gateway.failures["release:22"] = RuntimeError("Secret Title, Discogs token=hunter2")

    with pytest.raises(RuntimeError, match="Secret Title"):
        await discogs(session_factory, gateway)

    task = await only_task(session_factory)
    assert (task.status, task.error) == (TaskStatus.failed, "unexpected RuntimeError")
    # The batch that was rolled back is not counted: 20 went with 22, 10 and 12 were committed.
    async with session_factory() as session:
        fetched = await session.scalar(
            select(func.count())
            .select_from(DiscogsReleaseRow)
            .where(DiscogsReleaseRow.is_stub.is_(False))
        )
        everything = json.dumps(
            [list(row) for row in await session.execute(text("SELECT t::text FROM ops.tasks t"))]
        )
    assert task.counters["releases_fetched"] == fetched
    assert "hunter2" not in everything
    assert "Secret" not in everything


async def test_counters_and_links_roll_back_with_their_data(
    session_factory: Factory, gateway: FakeDiscogsGateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = SqlAlchemyDiscogsRepository.record_listing_page
    calls = 0

    async def fail_second(self: SqlAlchemyDiscogsRepository, *args: Any, **kw: Any) -> None:  # noqa: ANN401
        nonlocal calls
        calls += 1
        await record(self, *args, **kw)
        if calls == 2:
            raise RuntimeError("connection lost")

    monkeypatch.setattr(SqlAlchemyDiscogsRepository, "record_listing_page", fail_second)
    with pytest.raises(RuntimeError, match="connection lost"):
        await discogs(session_factory, gateway)

    task = await only_task(session_factory)
    assert task.counters["listing_pages"] == 1
    linked = await roles(session_factory, DiscogsTaskEntityRow, task.id)
    assert linked["release"] == {10: "member"}


async def test_a_role_only_gets_more_specific_and_links_do_not_multiply(
    session_factory: Factory,
) -> None:
    task = make_task(source=TaskSource.discogs)
    label = DiscogsEntityType.label
    async with session_factory() as session:
        await SqlAlchemyRepositories(session).tasks.save_task(task)
        provenance = SqlSourceProvenance(session, DiscogsTaskEntityRow)
        seen = []
        for role in ("discovered", "member", "discovered", "target", "member", "discovered"):
            await provenance.link_entities(
                task.id, [SourceEntityLink(label, 5, TaskEntityRole(role))]
            )
            seen.append(await session.scalar(select(DiscogsTaskEntityRow.role)))
        # Within one call the strongest wins too, and a large call is split into statements.
        many = [SourceEntityLink(label, n, TaskEntityRole.discovered) for n in range(100, 1400)]
        await provenance.link_entities(
            task.id,
            [
                SourceEntityLink(label, 6, TaskEntityRole.member),
                *many,
                SourceEntityLink(label, 6),
            ],
        )
        await provenance.link_entities(task.id, [])
        await session.commit()

    assert seen == ["discovered", "member", "member", "target", "target", "target"]
    linked = await roles(session_factory, DiscogsTaskEntityRow, task.id)
    assert linked["label"][6] == "member"
    assert len(linked["label"]) == 1302


BANDCAMP_ROLES = {
    "account": {LABEL_ID: "target", BAND_ID: "discovered"},
    "album": {5: "member", 6: "member", 7: "member", 8: "member"},
    "track": {5: "member"},
}
BANDCAMP_COUNTERS = {
    "account_fetched": 1,
    "listing_pages": 2,
    "releases_listed": 6,
    "releases_fetched": 3,
    "releases_gone": 2,
    "requests": 8,
}


async def test_a_bandcamp_account_run_is_a_task_that_keeps_id_spaces_apart(
    session_factory: Factory, world: FakeBandcamp
) -> None:
    report = await bandcamp(session_factory, world)

    task = await only_task(session_factory)
    assert report.task_id == task.id
    assert (task.source, task.kind, task.target) == (
        TaskSource.bandcamp,
        TaskKind.account,
        ACCOUNT_URL,
    )
    assert task.status is TaskStatus.succeeded
    assert task.counters == BANDCAMP_COUNTERS
    assert await roles(session_factory, BandcampTaskEntityRow, task.id) == BANDCAMP_ROLES

    await bandcamp(session_factory, world)

    again = (await tasks(session_factory))[-1]
    assert (again.status, again.counters) == (TaskStatus.succeeded, {"requests": 0})


@pytest.mark.parametrize("force", [False, True])
@pytest.mark.parametrize("budget", [1, 2, 3, 5])
async def test_bandcamp_continues_in_the_same_task(
    session_factory: Factory, world: FakeBandcamp, budget: int, force: bool
) -> None:
    if force:
        await bandcamp(session_factory, world)
    request = BandcampAccountRequest(ACCOUNT_URL, force=force)
    limits = RunLimits(max_requests=budget)
    report = await bandcamp(session_factory, world, request, limits=limits)
    while report.status is TaskStatus.partial:
        assert report.task_id is not None
        spec = await prepare_resume(
            lambda _=None: SqlAlchemyUnitOfWork(session_factory),
            report.task_id,
            False,
            ScrapeRequest(reference=""),
        )
        assert isinstance(spec, BandcampResumeSpec)
        report = await bandcamp(session_factory, world, spec.request, limits=limits, task=spec.task)

    found = await tasks(session_factory)
    assert len(found) == 1 + force
    assert found[-1].status is TaskStatus.succeeded
    assert found[-1].counters == BANDCAMP_COUNTERS | ({RESTARTED: 1} if force else {})
    assert await roles(session_factory, BandcampTaskEntityRow, found[-1].id) == BANDCAMP_ROLES


async def test_a_single_bandcamp_release_is_the_target_of_its_task(
    session_factory: Factory, world: FakeBandcamp
) -> None:
    await bandcamp(session_factory, world, BandcampReleaseRequest(release_url(ALBUM, 6)))

    task = await only_task(session_factory)
    assert (task.kind, task.target) == (TaskKind.release, release_url(ALBUM, 6))
    assert task.counters == {"releases_fetched": 1, "requests": 1}
    assert await roles(session_factory, BandcampTaskEntityRow, task.id) == {
        "album": {6: "target"},
        "account": {BAND_ID: "discovered"},
    }


async def test_a_refused_bandcamp_run_is_a_failed_task_that_resumes(
    session_factory: Factory, world: FakeBandcamp
) -> None:
    world.failures["release:album:6"] = BandcampBlockedError("no")
    await bandcamp(session_factory, world)
    failed = await only_task(session_factory)
    assert (failed.status, failed.error) == (TaskStatus.failed, "no")
    world.failures.clear()

    await bandcamp(session_factory, world, task=failed)

    task = await only_task(session_factory)
    assert (task.status, task.error) == (TaskStatus.succeeded, None)
    assert task.counters == BANDCAMP_COUNTERS | {"requests": 9}


@pytest.mark.parametrize("bad_url", [False, True])
async def test_a_bandcamp_run_that_cannot_begin_writes_and_changes_nothing(
    session_factory: Factory, world: FakeBandcamp, bad_url: bool
) -> None:
    request = BandcampAccountRequest("not a url" if bad_url else ACCOUNT_URL)
    fetcher = world if bad_url else FakeBandcamp(not_ready=BandcampError("no fetcher"))

    report = await bandcamp(session_factory, world, request, fetcher=fetcher)

    assert (report.status, report.task_id) == (TaskStatus.failed, None)
    assert report.error
    assert await tasks(session_factory) == []

    # Nor does resuming touch a task that is already there.
    await bandcamp(session_factory, world, limits=RunLimits(max_requests=2))
    before = await only_task(session_factory)
    await bandcamp(
        session_factory, world, request, fetcher=fetcher, task=await only_task(session_factory)
    )
    assert await only_task(session_factory) == before


def build(factory: Factory, stop: StopController | None = None) -> BuildCatalogUseCase:
    return BuildCatalogUseCase(lambda: SqlAlchemyCatalogUnitOfWork(factory), stop=stop)


async def catalog_names(factory: Factory) -> list[tuple[Any, ...]]:
    async with factory() as session:
        rows = await session.execute(text("SELECT id, name FROM catalog.artists ORDER BY id"))
        return [tuple(row) for row in rows]


async def test_catalog_builds_are_tasks_whether_they_succeed_or_not(
    session_factory: Factory, gateway: FakeDiscogsGateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    await discogs(session_factory, gateway)
    report = await build(session_factory).execute()
    done = (await tasks(session_factory))[-1]
    assert done.id == report.task_id
    assert (done.source, done.kind) == (TaskSource.catalog, TaskKind.catalog_build)
    assert (done.status, done.counters) == (TaskStatus.succeeded, report.counters)
    assert done.counters["artists"] == 1
    names = await catalog_names(session_factory)
    assert names
    async with session_factory() as session:
        provenance = SqlAlchemyRepositories(session).provenance
        assert await provenance.task_entity_counts(done.id, done.source) == {}

    write = SqlAlchemyCatalogStore.write

    async def fail_late(self: SqlAlchemyCatalogStore, content: CatalogContent) -> int:
        await write(self, content)
        raise RuntimeError("Secret Title")

    with monkeypatch.context() as patch:
        patch.setattr(SqlAlchemyCatalogStore, "write", fail_late)
        with pytest.raises(RuntimeError, match="Secret Title"):
            await build(session_factory).execute(force=True)
    failed = (await tasks(session_factory))[-1]
    assert (failed.status, failed.error) == (TaskStatus.failed, "unexpected RuntimeError")
    assert failed.counters == {}

    stop = StopController()
    stop.request(StopReason.interrupted)
    with pytest.raises(CatalogBuildError, match="unchanged"):
        await build(session_factory, stop).execute(force=True)
    stopped = (await tasks(session_factory))[-1]
    assert stopped.status is TaskStatus.partial
    assert "unchanged" in (stopped.error or "")
    assert await catalog_names(session_factory) == names


async def test_a_build_refused_by_another_does_not_touch_its_task(
    session_factory: Factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The second build starts while the first holds the lock, and loses."""
    load = SqlAlchemyCatalogStore.load_snapshot
    execute = AsyncSession.execute
    refused: list[Exception] = []

    async def impatient(self: AsyncSession, statement: Any, *args: Any, **kw: Any) -> Any:  # noqa: ANN401
        if "'5s'" in str(statement):
            statement = text("SET LOCAL lock_timeout = '50ms'")
        return await execute(self, statement, *args, **kw)

    async def load_while_another_starts(self: SqlAlchemyCatalogStore) -> Any:  # noqa: ANN401
        with pytest.raises(CatalogBusyError) as caught:
            await build(session_factory).execute()
        refused.append(caught.value)
        running, loser = await tasks(session_factory)
        assert running.status is TaskStatus.running
        assert (loser.status, loser.error) == (TaskStatus.failed, str(caught.value))
        return await load(self)

    monkeypatch.setattr(AsyncSession, "execute", impatient)
    monkeypatch.setattr(SqlAlchemyCatalogStore, "load_snapshot", load_while_another_starts)
    report = await build(session_factory).execute()

    assert len(refused) == 1
    winner, loser = await tasks(session_factory)
    assert (winner.id, winner.status) == (report.task_id, TaskStatus.succeeded)
    assert loser.status is TaskStatus.failed


async def test_deepen_counts_spotify_tasks_only(
    session_factory: Factory,
) -> None:
    """Discogs shares the kinds `artist_catalog` and `label` with Spotify."""
    old = datetime.now(UTC) - timedelta(days=1)
    async with session_factory() as session:
        store = SqlAlchemyRepositories(session)
        await store.catalog.upsert_artists([make_artist()])
        ours, theirs = make_task(), make_task(source=TaskSource.discogs)
        await store.tasks.save_task(theirs)
        artist = await store.queries.max_artist_id()

        async def link(task_id: UUID) -> None:
            now = datetime.now(UTC)
            await session.execute(
                insert(TaskEntityRow).values(
                    task_id=task_id,
                    entity_type="artist",
                    entity_id=artist,
                    role="target",
                    first_seen_at=now,
                    last_seen_at=now,
                )
            )

        async def owed() -> int:
            return await store.queries.count_artists_to_deepen(
                sources=[TaskKind.artist_catalog], scope=DeepScope.all, stale_before=old
            )

        await link(theirs.id)
        assert await owed() == 0
        await store.tasks.save_task(ours)
        await link(ours.id)
        assert await owed() == 1


async def test_the_history_is_filtered_by_source(
    session_factory: Factory, gateway: FakeDiscogsGateway, world: FakeBandcamp
) -> None:
    await discogs(session_factory, gateway)
    await bandcamp(session_factory, world)
    async with session_factory() as session:
        store = SqlAlchemyRepositories(session)
        await store.tasks.save_task(make_task(id=uuid4()))
        await session.commit()

        async def sources(*wanted: TaskSource) -> set[TaskSource]:
            found, total = await store.tasks.list_tasks(
                TaskListFilter(sources=wanted), limit=10, offset=0
            )
            assert len(found) == total
            return {task.source for task in found}

        assert await sources(TaskSource.discogs) == {TaskSource.discogs}
        both = (TaskSource.discogs, TaskSource.bandcamp)
        assert await sources(*both) == set(both)
        assert len(await sources()) == 3
        assert await session.scalar(select(func.count()).select_from(TaskRow)) == 3
