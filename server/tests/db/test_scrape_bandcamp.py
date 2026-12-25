"""The Bandcamp use case against a real database and a fake fetcher and parser."""

from collections.abc import Callable
from dataclasses import replace
from typing import Self

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.app.fakes import (
    RecordingProgress,
)
from tests.app.fakes_bandcamp import (
    ACCOUNT_URL,
    ALBUM,
    BAND_ID,
    LABEL_ID,
    TRACK,
    FakeBandcamp,
    full,
    listed,
    release_url,
)
from uyecat.app.dto import (
    ScrapeRequest,
)
from uyecat.app.scrape_bandcamp import (
    BandcampAccountRequest,
    BandcampReleaseRequest,
    BandcampReport,
    ScrapeBandcampUseCase,
)
from uyecat.app.stop import (
    NO_LIMITS,
    RunLimits,
    StopController,
    StopReason,
)
from uyecat.domain.bandcamp import (
    BandcampAccount,
    BandcampDocument,
    BandcampListingPage,
    BandcampLocator,
    ListedRelease,
)
from uyecat.domain.errors import (
    BandcampBlockedError,
    BandcampParseError,
    BandcampRedirectError,
    QuotaExhaustedError,
)
from uyecat.domain.models import (
    TaskStatus,
)
from uyemanager.app.resume import (
    BandcampResumeSpec,
    prepare_resume,
)
from uyemanager.infra.db import (
    mappers,
)
from uyemanager.infra.db.bandcamp.models import (
    BandcampAccountRow,
    BandcampListingRow,
    BandcampRawPayloadRow,
    BandcampReleaseRow,
    BandcampReleaseTagRow,
    BandcampTrackRow,
)
from uyemanager.infra.db.bandcamp.uow import (
    SqlAlchemyBandcampUnitOfWork,
)
from uyemanager.infra.db.models import (
    Base,
    TaskRow,
)
from uyemanager.infra.db.uow import (
    SqlAlchemyUnitOfWork,
)

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

SOLD_BY_BAND = 6
GONE_MISSING = 7
GONE_HIDDEN = 8
EXPECTED_FETCHED = [("album", 5), ("album", 6), ("track", 5)]
EXPECTED_GONE = [("album", GONE_MISSING), ("album", GONE_HIDDEN)]
TOTAL_REQUESTS = 8  # account, 2 listing pages, 5 releases


def build_world() -> FakeBandcamp:
    return FakeBandcamp(
        account=BandcampAccount(
            id=LABEL_ID, is_label=True, host="label.example.com", name="Label", location="Oslo"
        ),
        pages=[
            BandcampListingPage(
                releases=(
                    listed(ALBUM, 5),
                    listed(TRACK, 5),  # the same number as the album: another id space
                    listed(ALBUM, SOLD_BY_BAND, account_id=BAND_ID),
                ),
                has_more=True,
                total_pages=2,
            ),
            BandcampListingPage(
                releases=(
                    listed(ALBUM, GONE_MISSING),
                    listed(ALBUM, GONE_HIDDEN),
                    listed(TRACK, 5),
                ),
                has_more=False,
                total_pages=2,
            ),
        ],
        releases={
            (ALBUM, 5): full(ALBUM, 5),
            (TRACK, 5): full(TRACK, 5, title="A single", tracks=()),
            (ALBUM, SOLD_BY_BAND): full(ALBUM, SOLD_BY_BAND, account_id=BAND_ID, label="Label"),
            (ALBUM, GONE_HIDDEN): None,
        },
        missing={(ALBUM, GONE_MISSING)},
    )


class RunMeter:
    """Requests spent since this run started, like a real fetcher built per process."""

    def __init__(self, world: FakeBandcamp) -> None:
        self._world = world
        self._start = world.request_count

    @property
    def request_count(self) -> int:
        return self._world.request_count - self._start


@pytest.fixture
def world() -> FakeBandcamp:
    return build_world()


@pytest.fixture
def run(
    session_factory: async_sessionmaker[AsyncSession], world: FakeBandcamp
) -> Callable[..., object]:
    async def go(
        request: BandcampAccountRequest | None = None,
        *,
        limits: RunLimits = NO_LIMITS,
        batch: int = 2,
    ) -> BandcampReport:
        stop = StopController(limits, meter=RunMeter(world))
        use_case = ScrapeBandcampUseCase(
            world,
            world,
            lambda task_id=None: SqlAlchemyBandcampUnitOfWork(session_factory, task_id=task_id),
            stop=stop,
            release_batch=batch,
        )
        return await use_case.execute_account(request or BandcampAccountRequest(ACCOUNT_URL))

    return go


async def stored(session_factory: async_sessionmaker[AsyncSession]) -> dict[str, object]:
    async with session_factory() as session:
        releases = (await session.execute(select(BandcampReleaseRow))).scalars().all()
        links = (await session.execute(select(BandcampListingRow))).scalars().all()
        return {
            "fetched": sorted((r.item_type, r.id) for r in releases if not r.is_stub),
            "stubs": sorted((r.item_type, r.id) for r in releases if r.is_stub),
            "gone": sorted((r.item_type, r.id) for r in releases if r.gone_at),
            "links": sorted((link.account_id, link.item_type, link.release_id) for link in links),
        }


async def count(session_factory: async_sessionmaker[AsyncSession], model: type[Base]) -> int:
    async with session_factory() as session:
        return await session.scalar(select(func.count()).select_from(model)) or 0


async def test_full_run_collects_listing_releases_and_remembers_gone(
    run: Callable[..., object], session_factory: async_sessionmaker[AsyncSession]
) -> None:
    report: BandcampReport = await run()  # type: ignore[misc]

    assert report.status is TaskStatus.succeeded
    assert report.account_id == LABEL_ID
    assert report.counters == {
        "account_fetched": 1,
        "listing_pages": 2,
        "releases_listed": 6,
        "releases_fetched": 3,
        "releases_gone": 2,
    }
    assert report.requests == TOTAL_REQUESTS
    state = await stored(session_factory)
    assert state["fetched"] == EXPECTED_FETCHED
    assert state["gone"] == EXPECTED_GONE
    assert state["stubs"] == EXPECTED_GONE
    # The duplicate listing of track 5 is one link.
    assert len(state["links"]) == 5  # type: ignore[arg-type]


async def test_album_and_track_with_the_same_number_are_two_releases(
    run: Callable[..., object], session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await run()  # type: ignore[misc]

    async with session_factory() as session:
        album = await session.get(BandcampReleaseRow, ("album", 5))
        track = await session.get(BandcampReleaseRow, ("track", 5))
        tracks = (await session.execute(select(BandcampTrackRow))).scalars().all()
    assert album is not None
    assert track is not None
    assert album.title == "album 5"
    assert track.title == "A single"
    assert [(t.item_type, t.release_id) for t in tracks] == [("album", 5), ("album", 6)]


async def test_seller_and_artist_are_kept_apart(
    run: Callable[..., object], session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await run()  # type: ignore[misc]

    async with session_factory() as session:
        sold_by_label = await session.get(BandcampReleaseRow, ("album", 5))
        sold_by_band = await session.get(BandcampReleaseRow, ("album", SOLD_BY_BAND))
        label = await session.get(BandcampAccountRow, LABEL_ID)
        band = await session.get(BandcampAccountRow, BAND_ID)
    assert sold_by_label is not None
    assert sold_by_band is not None
    assert (sold_by_label.account_id, sold_by_label.artist) == (LABEL_ID, "Some Band")
    assert (sold_by_band.account_id, sold_by_band.artist) == (BAND_ID, "Some Band")
    assert label is not None
    assert (label.is_label, label.is_stub, label.name) == (True, False, "Label")
    # The seller of one release is known only as a reference: a stub.
    assert band is not None
    assert band.is_stub


async def test_raw_documents_are_stored_unless_switched_off(
    run: Callable[..., object], session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await run(BandcampAccountRequest(ACCOUNT_URL, store_raw_payloads=False))  # type: ignore[misc]
    assert await count(session_factory, BandcampRawPayloadRow) == 0

    await run(BandcampAccountRequest(ACCOUNT_URL, force=True))  # type: ignore[misc]

    async with session_factory() as session:
        raw = (await session.execute(select(BandcampRawPayloadRow))).scalars().all()
    assert sorted((r.entity_type, r.entity_id) for r in raw) == [
        ("account", LABEL_ID),
        ("album", 5),
        ("album", 6),
        ("track", 5),
    ]
    assert {r.content_type for r in raw} == {"text/plain"}


async def test_a_finished_run_rerun_costs_nothing(
    run: Callable[..., object], world: FakeBandcamp
) -> None:
    await run()  # type: ignore[misc]
    spent = world.request_count

    report: BandcampReport = await run()  # type: ignore[misc]

    assert report.status is TaskStatus.succeeded
    assert world.request_count == spent
    assert report.counters == {}


async def test_refresh_rewalks_listing_and_fetches_only_new_releases(
    run: Callable[..., object],
    world: FakeBandcamp,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await run()  # type: ignore[misc]
    world.pages[0] = BandcampListingPage(
        releases=(*world.pages[0].releases, listed(ALBUM, 9)),
        has_more=True,
        total_pages=2,
    )
    world.releases[(ALBUM, 9)] = full(ALBUM, 9)
    spent = world.request_count

    report: BandcampReport = await run(  # type: ignore[misc]
        BandcampAccountRequest(ACCOUNT_URL, refresh=True)
    )

    assert report.status is TaskStatus.succeeded
    assert report.counters == {
        "listing_refreshed": 1,
        "listing_pages": 2,
        "releases_listed": 7,
        "releases_fetched": 1,
    }
    # Two listing pages and the one new release; old releases and gone ones are not fetched.
    assert world.request_count - spent == 3
    state = await stored(session_factory)
    assert ("album", 9) in state["fetched"]  # type: ignore[operator]
    assert state["gone"] == EXPECTED_GONE


async def test_a_gone_release_is_not_requested_again(
    run: Callable[..., object], world: FakeBandcamp
) -> None:
    await run()  # type: ignore[misc]
    await run()  # type: ignore[misc]

    assert world.count("release:album:7") == 1
    assert world.count("release:album:8") == 1


async def test_force_restarts_the_listing_and_refetches_everything(
    run: Callable[..., object],
    world: FakeBandcamp,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await run()  # type: ignore[misc]
    async with session_factory() as session:
        first = await session.scalar(
            select(BandcampReleaseRow.fetched_at).where(BandcampReleaseRow.id == SOLD_BY_BAND)
        )

    report: BandcampReport = await run(BandcampAccountRequest(ACCOUNT_URL, force=True))  # type: ignore[misc]

    assert report.status is TaskStatus.succeeded
    assert report.counters["releases_fetched"] == 3
    assert report.counters["listing_pages"] == 2
    # Gone releases are tried again, and found gone again.
    assert report.counters["releases_gone"] == 2
    assert world.count("account") == 2
    async with session_factory() as session:
        second = await session.scalar(
            select(BandcampReleaseRow.fetched_at).where(BandcampReleaseRow.id == SOLD_BY_BAND)
        )
    assert first is not None
    assert second is not None
    assert second > first


async def test_force_gives_a_release_that_came_back_a_second_life(
    run: Callable[..., object],
    world: FakeBandcamp,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await run()  # type: ignore[misc]
    world.missing.clear()
    world.releases[(ALBUM, GONE_MISSING)] = full(ALBUM, GONE_MISSING)

    await run(BandcampAccountRequest(ACCOUNT_URL, force=True))  # type: ignore[misc]

    state = await stored(session_factory)
    assert ("album", GONE_MISSING) in state["fetched"]  # type: ignore[operator]
    assert state["gone"] == [("album", GONE_HIDDEN)]


async def test_a_resumed_force_refresh_does_not_walk_the_listing_again(
    run: Callable[..., object],
    world: FakeBandcamp,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    request = BandcampAccountRequest(ACCOUNT_URL, force=True, refresh=True)
    first: BandcampReport = await run(request, limits=RunLimits(max_units=1))  # type: ignore[misc]
    assert first.status is TaskStatus.partial
    assert first.task_id is not None
    spec = await prepare_resume(
        lambda _=None: SqlAlchemyUnitOfWork(session_factory),
        first.task_id,
        False,
        ScrapeRequest(reference=""),
    )
    assert isinstance(spec, BandcampResumeSpec)
    assert isinstance(spec.request, BandcampAccountRequest)
    use_case = ScrapeBandcampUseCase(
        world,
        world,
        lambda task_id=None: SqlAlchemyBandcampUnitOfWork(session_factory, task_id=task_id),
        stop=StopController(NO_LIMITS, meter=RunMeter(world)),
    )

    second = await use_case.execute_account(spec.request, existing_task=spec.task)

    assert second.status is TaskStatus.succeeded
    assert world.count("listing:") == 2  # both before the stop


@pytest.mark.parametrize("force", [False, True])
@pytest.mark.parametrize("budget", [1, 2, 3, 4, 5, 7])
async def test_stopping_at_any_point_resumes_without_waste(
    run: Callable[..., object],
    world: FakeBandcamp,
    session_factory: async_sessionmaker[AsyncSession],
    budget: int,
    force: bool,
) -> None:
    """Budgets 1..5 stop in the account, the listing and the release queues in turn."""
    if force:
        await run()  # type: ignore[misc]
    before = world.count("release:")

    report: BandcampReport = await run(  # type: ignore[misc]
        BandcampAccountRequest(ACCOUNT_URL, force=force), limits=RunLimits(max_requests=budget)
    )
    runs = 1
    while report.status is TaskStatus.partial:
        assert report.stop_reason is StopReason.budget
        report = await run(limits=RunLimits(max_requests=budget))  # type: ignore[misc]
        runs += 1
        assert runs < 100

    assert report.status is TaskStatus.succeeded
    state = await stored(session_factory)
    assert state["fetched"] == EXPECTED_FETCHED
    assert state["gone"] == EXPECTED_GONE
    # Five release fetches however often it was interrupted; a forced run asks once more
    # for each, the gone ones included.
    assert world.count("release:") - before == 5
    assert world.count("listing:") == (4 if force else 2)


async def test_a_unit_budget_stops_between_releases(
    run: Callable[..., object], session_factory: async_sessionmaker[AsyncSession]
) -> None:
    report: BandcampReport = await run(limits=RunLimits(max_units=1))  # type: ignore[misc]

    assert report.status is TaskStatus.partial
    assert report.stop_reason is StopReason.budget
    assert len((await stored(session_factory))["fetched"]) == 1  # type: ignore[arg-type]


async def test_blocked_access_stops_the_run_and_keeps_committed_work(
    run: Callable[..., object],
    world: FakeBandcamp,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    world.failures["release:album:6"] = BandcampBlockedError("forbidden")

    report: BandcampReport = await run(batch=5)  # type: ignore[misc]

    assert report.status is TaskStatus.failed
    assert report.error == "forbidden"
    # Nothing after the blocked request was asked for.
    assert world.count("release:") == 2
    state = await stored(session_factory)
    assert state["fetched"] == [("album", 5)]
    assert await count(session_factory, BandcampAccountRow) >= 1

    del world.failures["release:album:6"]
    report = await run()  # type: ignore[misc]

    assert report.status is TaskStatus.succeeded
    assert (await stored(session_factory))["fetched"] == EXPECTED_FETCHED
    assert world.count("account") == 1
    assert world.count("listing:") == 2


async def test_blocked_access_during_the_listing_keeps_the_pages_already_recorded(
    run: Callable[..., object],
    world: FakeBandcamp,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    world.failures["listing:2"] = BandcampBlockedError("challenge")

    report: BandcampReport = await run()  # type: ignore[misc]

    assert report.status is TaskStatus.failed
    state = await stored(session_factory)
    assert len(state["links"]) == 3  # type: ignore[arg-type]
    assert state["fetched"] == []

    del world.failures["listing:2"]
    await run()  # type: ignore[misc]

    assert world.count("listing:") == 3  # page 1 once, page 2 twice
    assert (await stored(session_factory))["fetched"] == EXPECTED_FETCHED


async def test_a_long_retry_after_is_a_stop_not_a_failure(
    run: Callable[..., object], world: FakeBandcamp
) -> None:
    world.failures["release:album:6"] = QuotaExhaustedError("wait")

    report: BandcampReport = await run()  # type: ignore[misc]

    assert report.status is TaskStatus.partial
    assert report.stop_reason is StopReason.quota


async def test_an_unknown_account_fails_before_anything_is_stored(
    run: Callable[..., object],
    world: FakeBandcamp,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    world.account = None

    report: BandcampReport = await run()  # type: ignore[misc]

    assert report.status is TaskStatus.failed
    assert "no account" in (report.error or "")
    assert await count(session_factory, BandcampAccountRow) == 0


async def test_a_listing_that_ends_early_still_ends(
    run: Callable[..., object], world: FakeBandcamp
) -> None:
    # Page 2 is announced but empty, and page 3 would never come: an empty page is the end.
    world.pages[1] = BandcampListingPage(has_more=True)

    report: BandcampReport = await run()  # type: ignore[misc]

    assert report.status is TaskStatus.succeeded
    assert world.count("listing:") == 2


async def test_a_listing_that_repeats_its_page_ends(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    world = build_world()
    page = BandcampListingPage(releases=(listed(ALBUM, 5),), has_more=True)
    world.pages = [page, page, page]
    use_case = ScrapeBandcampUseCase(
        world,
        world,
        lambda task_id=None: SqlAlchemyBandcampUnitOfWork(session_factory, task_id=task_id),
        stop=StopController(NO_LIMITS, meter=RunMeter(world)),
    )

    report = await use_case.execute_account(BandcampAccountRequest(ACCOUNT_URL))

    assert report.status is TaskStatus.succeeded
    assert world.count("listing:") == 2


async def test_a_listing_that_shrinks_while_paged_ends_at_the_last_page(
    run: Callable[..., object],
    world: FakeBandcamp,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    world.pages = world.pages[:1]  # page 1 still says has_more; page 2 is not there

    report: BandcampReport = await run()  # type: ignore[misc]

    assert report.status is TaskStatus.succeeded
    assert (await stored(session_factory))["fetched"] == [("album", 5), ("album", 6), ("track", 5)]


async def test_an_answer_for_another_release_is_never_stored_under_the_asked_key(
    run: Callable[..., object],
    world: FakeBandcamp,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    world.releases[(ALBUM, 5)] = full(ALBUM, 99)

    await run()  # type: ignore[misc]

    state = await stored(session_factory)
    assert ("album", 5) in state["gone"]  # type: ignore[operator]
    assert ("album", 99) not in state["fetched"]  # type: ignore[operator]


async def test_a_release_listed_without_a_url_is_a_counted_failure(
    run: Callable[..., object],
    world: FakeBandcamp,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    world.pages = [
        BandcampListingPage(
            releases=(ListedRelease(item_type=ALBUM, id=4), listed(ALBUM, 5)), has_more=False
        )
    ]

    report: BandcampReport = await run()  # type: ignore[misc]

    assert report.status is TaskStatus.partial
    assert report.attempt_counters["releases_failed"] == 1
    assert (await stored(session_factory))["fetched"] == [("album", 5)]


async def test_a_failing_release_is_stepped_over_and_tried_again_later(
    run: Callable[..., object],
    world: FakeBandcamp,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    world.failures["release:album:6"] = BandcampParseError("garbled")

    report: BandcampReport = await run()  # type: ignore[misc]

    assert report.status is TaskStatus.partial
    assert report.stop_reason is None
    assert report.error == "releases not fetched: 1; the next run tries them again"
    assert report.attempt_counters["releases_failed"] == 1
    assert world.count("release:album:6") == 1
    assert (await stored(session_factory))["fetched"] == [("album", 5), ("track", 5)]

    del world.failures["release:album:6"]
    report = await run()  # type: ignore[misc]

    assert report.status is TaskStatus.succeeded
    assert (await stored(session_factory))["fetched"] == EXPECTED_FETCHED


def list_albums(world: FakeBandcamp, ids: range) -> None:
    world.pages = [
        BandcampListingPage(releases=tuple(listed(ALBUM, i) for i in ids), has_more=False)
    ]
    world.releases = {(ALBUM, i): full(ALBUM, i) for i in ids}


async def test_five_failures_in_a_row_end_the_run(
    run: Callable[..., object], world: FakeBandcamp
) -> None:
    list_albums(world, range(10, 17))
    for i in range(10, 17):
        world.failures[f"release:album:{i}"] = BandcampParseError("garbled")

    report: BandcampReport = await run()  # type: ignore[misc]

    assert (report.status, report.transient) == (TaskStatus.failed, False)
    assert report.error == "garbled"
    assert report.attempt_counters["releases_failed"] == 5
    assert world.count("release:") == 5


async def test_redirect_loops_do_not_end_the_run(
    run: Callable[..., object],
    world: FakeBandcamp,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    list_albums(world, range(10, 18))
    for i in range(10, 16):
        world.failures[f"release:album:{i}"] = BandcampRedirectError("redirects in a loop")

    report: BandcampReport = await run()  # type: ignore[misc]

    assert report.status is TaskStatus.partial
    assert report.attempt_counters["releases_failed"] == 6
    assert (await stored(session_factory))["fetched"] == [("album", 16), ("album", 17)]


async def test_a_success_resets_the_run_of_failures(
    run: Callable[..., object], world: FakeBandcamp
) -> None:
    list_albums(world, range(10, 19))
    for i in (10, 11, 12, 13, 15, 16, 17, 18):
        world.failures[f"release:album:{i}"] = BandcampParseError("garbled")

    report: BandcampReport = await run()  # type: ignore[misc]

    assert report.status is TaskStatus.partial
    assert report.attempt_counters["releases_failed"] == 8
    assert report.counters["releases_fetched"] == 1


async def test_nothing_is_fetched_inside_a_unit_of_work(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    held: list[str] = []
    open_units = 0

    class Unit(SqlAlchemyBandcampUnitOfWork):
        async def __aenter__(self) -> Self:
            nonlocal open_units
            await super().__aenter__()
            open_units += 1
            return self

        async def __aexit__(self, *args: object) -> None:
            nonlocal open_units
            open_units -= 1
            await super().__aexit__(*args)  # type: ignore[arg-type]

    class Watching(FakeBandcamp):
        async def fetch(self, locator: BandcampLocator) -> BandcampDocument:
            if open_units:
                held.append(locator.url)
            return await super().fetch(locator)

    world = Watching(**vars(build_world()))
    use_case = ScrapeBandcampUseCase(
        world,
        world,
        lambda task_id=None: Unit(session_factory, task_id=task_id),
        stop=StopController(NO_LIMITS, meter=RunMeter(world)),
    )

    report = await use_case.execute_account(BandcampAccountRequest(ACCOUNT_URL))

    assert report.status is TaskStatus.succeeded
    assert held == []


async def test_refresh_keeps_the_refetches_an_interrupted_force_still_owes(
    run: Callable[..., object], world: FakeBandcamp
) -> None:
    await run()  # type: ignore[misc]
    forced: BandcampReport = await run(  # type: ignore[misc]
        BandcampAccountRequest(ACCOUNT_URL, force=True), limits=RunLimits(max_units=1)
    )
    assert forced.status is TaskStatus.partial

    await run(BandcampAccountRequest(ACCOUNT_URL, refresh=True))  # type: ignore[misc]

    assert world.count("release:album:6") == 2
    assert world.count("release:track:5") == 2


async def test_other_schemas_are_untouched(
    run: Callable[..., object], session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await run()  # type: ignore[misc]

    async with session_factory() as session:
        for table in Base.metadata.sorted_tables:
            if table.schema in ("bandcamp", "ops"):  # `ops` is the journal every source writes
                continue
            if table.fullname == "catalog.changes":  # every write to a source is announced there
                continue
            rows = await session.scalar(select(func.count()).select_from(table))
            assert rows == 0, table.fullname


@pytest.fixture
def single(
    session_factory: async_sessionmaker[AsyncSession], world: FakeBandcamp
) -> Callable[..., object]:
    async def go(url: str, *, raw: bool = True) -> BandcampReport:
        use_case = ScrapeBandcampUseCase(
            world,
            world,
            lambda task_id=None: SqlAlchemyBandcampUnitOfWork(session_factory, task_id=task_id),
            stop=StopController(NO_LIMITS, meter=RunMeter(world)),
        )
        return await use_case.execute_release(BandcampReleaseRequest(url, store_raw_payloads=raw))

    return go


async def test_a_single_release_is_stored_with_its_seller_as_a_stub(
    single: Callable[..., object], session_factory: async_sessionmaker[AsyncSession]
) -> None:
    report: BandcampReport = await single(release_url(ALBUM, SOLD_BY_BAND))  # type: ignore[misc]

    assert report.status is TaskStatus.succeeded
    assert (report.item_type, report.release_id, report.account_id) == (ALBUM, 6, BAND_ID)
    async with session_factory() as session:
        release = await session.get(BandcampReleaseRow, ("album", 6))
        seller = await session.get(BandcampAccountRow, BAND_ID)
        tags = (await session.execute(select(BandcampReleaseTagRow))).scalars().all()
    assert release is not None
    assert not release.is_stub
    assert release.upc_normalized == "123456789012"
    assert seller is not None
    assert seller.is_stub
    assert [t.tag for t in tags] == ["ambient", "drone"]
    assert await count(session_factory, BandcampRawPayloadRow) == 1
    assert await count(session_factory, BandcampListingRow) == 0


async def test_an_unknown_single_release_fails_and_stores_nothing(
    single: Callable[..., object], session_factory: async_sessionmaker[AsyncSession]
) -> None:
    report: BandcampReport = await single(release_url(ALBUM, GONE_HIDDEN))  # type: ignore[misc]

    assert report.status is TaskStatus.failed
    assert "no release" in (report.error or "")
    assert await count(session_factory, BandcampReleaseRow) == 0


@pytest.mark.parametrize("url", ["not a url", "https://[x/album/1"])
async def test_a_malformed_url_fails_before_any_request(
    single: Callable[..., object], world: FakeBandcamp, url: str
) -> None:
    report: BandcampReport = await single(url)  # type: ignore[misc]

    assert report.status is TaskStatus.failed
    assert world.calls == []


async def test_blocked_access_on_a_single_release_fails(
    single: Callable[..., object], world: FakeBandcamp
) -> None:
    world.failures["release:album:5"] = BandcampBlockedError("no")

    report: BandcampReport = await single(release_url(ALBUM, 5))  # type: ignore[misc]

    assert report.status is TaskStatus.failed


def test_report_dict_carries_ids_and_counters_only() -> None:
    report = BandcampReport(
        "release",
        "https://x.example.com/album/1",
        TaskStatus.succeeded,
        account_id=1,
        item_type=ALBUM,
        release_id=2,
        counters={"b": 1, "a": 2},
    )

    assert report.as_dict()["counters"] == {"a": 2, "b": 1}
    assert report.as_dict()["item_type"] == "album"


async def test_an_account_that_redirects_is_found_again_by_the_host_asked_for(
    run: Callable[..., object],
    world: FakeBandcamp,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    assert world.account is not None
    # What the parser reports after a redirect to the account's own domain.
    world.account = replace(world.account, host="own-domain.example.com")

    await run()  # type: ignore[misc]
    again: BandcampReport = await run()  # type: ignore[misc]

    assert again.requests == 0
    async with session_factory() as session:
        account = await session.get(BandcampAccountRow, LABEL_ID)
    assert account is not None
    assert account.host == "label.example.com"


async def test_an_account_asked_for_by_a_second_host_is_then_known_by_it(
    run: Callable[..., object], session_factory: async_sessionmaker[AsyncSession]
) -> None:
    other = BandcampAccountRequest("https://own-domain.example.com")
    await run()  # type: ignore[misc]

    first: BandcampReport = await run(other)  # type: ignore[misc]
    second: BandcampReport = await run(other)  # type: ignore[misc]

    # One request to learn it is the same account, whose releases are already stored.
    assert (first.requests, second.requests) == (1, 0)
    assert await count(session_factory, BandcampAccountRow) == 2


async def test_progress_counts_the_releases_earlier_attempts_fetched(
    session_factory: async_sessionmaker[AsyncSession], world: FakeBandcamp
) -> None:
    def scrape(progress: RecordingProgress, limits: RunLimits) -> ScrapeBandcampUseCase:
        return ScrapeBandcampUseCase(
            world,
            world,
            lambda task_id=None: SqlAlchemyBandcampUnitOfWork(session_factory, task_id=task_id),
            stop=StopController(limits, meter=RunMeter(world)),
            progress=progress,
        )

    request = BandcampAccountRequest(ACCOUNT_URL)
    first, second = RecordingProgress(), RecordingProgress()
    report = await scrape(first, RunLimits(max_units=1)).execute_account(request)
    async with session_factory() as session:
        row = await session.get(TaskRow, report.task_id)
    assert row is not None

    await scrape(second, NO_LIMITS).execute_account(request, existing_task=mappers.to_task(row))

    assert first.calls == [("total", 5), ("advance", 1)]
    assert second.calls[:2] == [("total", 5), ("advance", 1)]
    assert sum(step for kind, step in second.calls if kind == "advance") == 5
