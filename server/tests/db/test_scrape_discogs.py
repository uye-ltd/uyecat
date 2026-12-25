"""The Discogs use case against a real database and a canned gateway."""

from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from types import TracebackType
from typing import Self

import httpx
import pytest
import respx
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.app.fakes import (
    RecordingProgress,
)
from tests.app.fakes_discogs import (
    FakeDiscogsGateway,
    listing,
)
from uyecat.app.dto import (
    ScrapeRequest,
)
from uyecat.app.scrape_discogs import (
    DiscogsReport,
    DiscogsRequest,
    ScrapeDiscogsUseCase,
)
from uyecat.app.stop import (
    MAX_CONSECUTIVE_FAILURES,
    NO_LIMITS,
    RunLimits,
    StopController,
    StopReason,
)
from uyecat.domain.discogs import (
    DiscogsArtist,
    DiscogsLabel,
    DiscogsMaster,
    DiscogsRelease,
    DiscogsTarget,
    ListedMaster,
    ListedRelease,
    ReleaseArtist,
)
from uyecat.domain.errors import (
    QuotaExhaustedError,
    ScraperError,
)
from uyecat.domain.models import (
    TaskStatus,
)
from uyecat.infra.discogs.client import (
    DiscogsHttpClient,
)
from uyecat.infra.discogs.errors import (
    DiscogsApiError,
)
from uyecat.infra.discogs.gateway import (
    DiscogsApiGateway,
)
from uyecat.infra.http.ratelimit import (
    AsyncTokenBucket,
)
from uyecat_tests.helpers import (
    make_discogs_settings,
)
from uyemanager.app.resume import (
    DiscogsResumeSpec,
    prepare_resume,
)
from uyemanager.infra.db import (
    mappers,
)
from uyemanager.infra.db.discogs.models import (
    DiscogsMasterRow,
    DiscogsRawPayloadRow,
    DiscogsReleaseListingRow,
    DiscogsReleaseRow,
    DiscogsReleaseTrackRow,
    DiscogsTaskEntityRow,
)
from uyemanager.infra.db.discogs.uow import (
    SqlAlchemyDiscogsUnitOfWork,
)
from uyemanager.infra.db.models import (
    TaskRow,
)
from uyemanager.infra.db.uow import (
    SqlAlchemyUnitOfWork,
)

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

ARTIST = 1
LABEL = 7
# Master 12 and release 12 are different things that happen to share a number.
MASTER = 12
SECOND_MASTER = 13
GONE_EDITION = 21
GONE_MASTER = 14


def rel(release_id: int, title: str = "", master_id: int | None = None) -> DiscogsRelease:
    return DiscogsRelease(
        id=release_id,
        master_id=master_id,
        title=title or f"Release {release_id}",
        artists=(ReleaseArtist(name="Band (2)", artist_id=ARTIST),),
    )


def build_gateway() -> FakeDiscogsGateway:
    main = "Main"
    return FakeDiscogsGateway(
        artists={ARTIST: DiscogsArtist(id=ARTIST, name="Band (2)")},
        labels={LABEL: DiscogsLabel(id=LABEL, name="Label")},
        artist_pages={
            ARTIST: [
                listing(
                    1,
                    2,
                    releases=(
                        ListedRelease(id=10, role=main),
                        ListedRelease(id=11, role="Appearance"),
                    ),
                    masters=(
                        ListedMaster(id=MASTER, title="Master twelve", role=main),
                        ListedMaster(id=SECOND_MASTER, title="Other", role="Appearance"),
                    ),
                ),
                listing(
                    2,
                    2,
                    releases=(
                        ListedRelease(id=12, title="Release twelve", role=main),
                        ListedRelease(id=10, role=main),  # shifted from page 1
                    ),
                    masters=(ListedMaster(id=GONE_MASTER, role=main),),
                ),
            ]
        },
        label_pages={
            LABEL: [
                listing(1, 2, releases=(ListedRelease(id=30), ListedRelease(id=31))),
                listing(2, 2, releases=(ListedRelease(id=32),)),
            ]
        },
        versions={
            MASTER: [
                listing(1, 2, releases=(ListedRelease(id=20), ListedRelease(id=GONE_EDITION))),
                listing(2, 2, releases=(ListedRelease(id=22),)),
            ],
            SECOND_MASTER: [listing(1, 1, releases=(ListedRelease(id=40),))],
        },
        releases={
            **{i: rel(i) for i in (10, 11, 30, 31, 32)},
            **{i: rel(i, master_id=MASTER) for i in (20, 22)},
            40: rel(40, master_id=SECOND_MASTER),
            12: rel(12, "Release twelve"),
        },
    )


class RunMeter:
    """Requests spent since this run started, like a real client built per process."""

    def __init__(self, gateway: FakeDiscogsGateway) -> None:
        self._gateway = gateway
        self._start = gateway.request_count

    @property
    def request_count(self) -> int:
        return self._gateway.request_count - self._start


@pytest.fixture
def gateway() -> FakeDiscogsGateway:
    return build_gateway()


@pytest.fixture
def run(
    session_factory: async_sessionmaker[AsyncSession], gateway: FakeDiscogsGateway
) -> Callable[..., object]:
    async def go(
        request: DiscogsRequest | None = None,
        *,
        limits: RunLimits = NO_LIMITS,
        batch: int = 2,
    ) -> tuple[DiscogsReport, StopController]:
        stop = StopController(limits, meter=RunMeter(gateway))
        use_case = ScrapeDiscogsUseCase(
            gateway,
            lambda task_id=None: SqlAlchemyDiscogsUnitOfWork(session_factory, task_id=task_id),
            stop=stop,
            release_batch=batch,
        )
        report = await use_case.execute(request or DiscogsRequest(DiscogsTarget.artist, ARTIST))
        return report, stop

    return go


async def stored(session_factory: async_sessionmaker[AsyncSession]) -> dict[str, object]:
    async with session_factory() as session:
        releases = (await session.execute(select(DiscogsReleaseRow))).scalars().all()
        masters = (await session.execute(select(DiscogsMasterRow))).scalars().all()
        links = (await session.execute(select(DiscogsReleaseListingRow))).scalars().all()
        return {
            "fetched": sorted(r.id for r in releases if not r.is_stub),
            "stubs": sorted(r.id for r in releases if r.is_stub),
            "gone": sorted(r.id for r in releases if r.gone_at),
            "masters": sorted((m.id, bool(m.gone_at)) for m in masters),
            "links": sorted((link.target_type, link.target_id, link.release_id) for link in links),
        }


EXPECTED_FETCHED = [10, 12, 20, 22]


async def test_full_run_collects_main_work_and_all_editions(
    run: Callable[..., object],
    gateway: FakeDiscogsGateway,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    report, _ = await run()  # type: ignore[misc]

    assert report.status is TaskStatus.succeeded
    assert report.counters["releases_fetched"] == 4
    assert report.counters["releases_gone"] == 1
    assert report.counters["masters_gone"] == 1
    assert report.counters["masters_expanded"] == 1
    assert report.counters["items_skipped_by_role"] == 2
    state = await stored(session_factory)
    assert state["fetched"] == EXPECTED_FETCHED
    assert state["gone"] == [GONE_EDITION]
    assert (GONE_MASTER, True) in state["masters"]  # type: ignore[operator]
    # Appearance items are not collected by default, nor the master they would bring.
    assert 11 not in state["fetched"]
    assert gateway.count("versions:13") == 0
    assert gateway.count("release:11") == 0
    # The shifted duplicate is one link.
    assert [link for link in state["links"] if link[2] == 10] == [("artist", ARTIST, 10)]  # type: ignore[attr-defined]


async def test_master_ids_stay_out_of_the_release_id_space(
    run: Callable[..., object], session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await run()  # type: ignore[misc]

    async with session_factory() as session:
        master = await session.get(DiscogsMasterRow, MASTER)
        release = await session.get(DiscogsReleaseRow, MASTER)
    assert master is not None
    assert master.title == "Master twelve"
    assert master.versions_completed_at is not None
    assert release is not None
    assert release.title == "Release twelve"
    assert not release.is_stub
    # The master's editions are recorded as releases linked to the target.
    state = await stored(session_factory)
    assert {20, 22}.issubset({link[2] for link in state["links"]})  # type: ignore[attr-defined]


async def test_all_roles_includes_appearances_and_their_masters(
    run: Callable[..., object], session_factory: async_sessionmaker[AsyncSession]
) -> None:
    report, _ = await run(DiscogsRequest(DiscogsTarget.artist, ARTIST, all_roles=True))  # type: ignore[misc]

    assert report.counters["items_skipped_by_role"] == 0
    state = await stored(session_factory)
    assert {11, 40}.issubset(state["fetched"])  # type: ignore[arg-type]


async def test_a_finished_run_rerun_costs_nothing(
    run: Callable[..., object], gateway: FakeDiscogsGateway
) -> None:
    await run()  # type: ignore[misc]
    spent = gateway.request_count

    report, _ = await run()  # type: ignore[misc]

    assert report.status is TaskStatus.succeeded
    assert gateway.request_count == spent
    assert report.counters == {}


async def test_a_gone_release_is_not_requested_again(
    run: Callable[..., object], gateway: FakeDiscogsGateway
) -> None:
    await run()  # type: ignore[misc]
    await run()  # type: ignore[misc]

    assert gateway.count(f"release:{GONE_EDITION}") == 1
    assert gateway.count(f"versions:{GONE_MASTER}") == 1


async def test_force_restarts_the_listing_and_refetches_everything(
    run: Callable[..., object],
    gateway: FakeDiscogsGateway,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await run()  # type: ignore[misc]
    before = gateway.request_count
    async with session_factory() as session:
        first = await session.scalar(
            select(DiscogsReleaseRow.fetched_at).where(DiscogsReleaseRow.id == 10)
        )

    report, _ = await run(DiscogsRequest(DiscogsTarget.artist, ARTIST, force=True))  # type: ignore[misc]

    assert report.status is TaskStatus.succeeded
    assert report.counters["releases_fetched"] == 4
    assert report.counters["listing_pages"] == 2
    # Gone items are tried again, and found gone again.
    assert report.counters["releases_gone"] == 1
    assert report.counters["masters_gone"] == 1
    assert gateway.count("artist:") == 2
    assert gateway.request_count > before
    async with session_factory() as session:
        second = await session.scalar(
            select(DiscogsReleaseRow.fetched_at).where(DiscogsReleaseRow.id == 10)
        )
    assert first is not None
    assert second is not None
    assert second > first


REFRESH = DiscogsRequest(DiscogsTarget.artist, ARTIST, refresh=True)


def add_releases(gateway: FakeDiscogsGateway) -> None:
    """Add a release to the artist's listing, and an edition to the master on it."""
    first = gateway.artist_pages[ARTIST][0]
    gateway.artist_pages[ARTIST][0] = replace(
        first, releases=(*first.releases, ListedRelease(id=15, role="Main"))
    )
    last = gateway.versions[MASTER][1]
    gateway.versions[MASTER][1] = replace(last, releases=(*last.releases, ListedRelease(id=23)))
    gateway.releases |= {15: rel(15), 23: rel(23, master_id=MASTER)}


async def test_refresh_reads_the_lists_again_and_fetches_only_what_is_new(
    run: Callable[..., object],
    gateway: FakeDiscogsGateway,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await run()  # type: ignore[misc]
    add_releases(gateway)
    gateway.calls.clear()

    report, _ = await run(REFRESH)  # type: ignore[misc]

    assert report.status is TaskStatus.succeeded
    # Neither the artist, nor stored releases, nor what was gone (21 and master 14).
    assert gateway.calls == [
        "artist_page:1:1",
        "artist_page:1:2",
        "versions:12:1",
        "versions:12:2",
        "release:15",
        "release:23",
    ]
    assert report.counters["listing_refreshed"] == 1
    assert "listing_restarted" not in report.counters
    assert (await stored(session_factory))["gone"] == [GONE_EDITION]


async def test_refresh_keeps_the_refetches_an_interrupted_force_still_owes(
    run: Callable[..., object], gateway: FakeDiscogsGateway
) -> None:
    await run()  # type: ignore[misc]
    force = DiscogsRequest(DiscogsTarget.artist, ARTIST, force=True)
    await run(force, limits=RunLimits(max_units=1))  # type: ignore[misc]
    gateway.calls.clear()

    report, _ = await run(REFRESH)  # type: ignore[misc]

    assert report.counters["releases_fetched"] == 3
    assert gateway.count("release:10") == 0  # refetched before the interruption


@pytest.mark.parametrize("force", [False, True])
async def test_a_resumed_refresh_goes_on_where_it_stopped(
    run: Callable[..., object],
    gateway: FakeDiscogsGateway,
    session_factory: async_sessionmaker[AsyncSession],
    force: bool,
) -> None:
    await run()  # type: ignore[misc]
    add_releases(gateway)
    gateway.calls.clear()
    first, _ = await run(  # type: ignore[misc]
        replace(REFRESH, force=force), limits=RunLimits(max_units=1)
    )
    assert first.status is TaskStatus.partial
    spec = await prepare_resume(
        lambda _=None: SqlAlchemyUnitOfWork(session_factory),
        first.task_id,
        False,
        ScrapeRequest(reference=""),
    )
    assert isinstance(spec, DiscogsResumeSpec)

    report = await ScrapeDiscogsUseCase(
        gateway,
        lambda task_id=None: SqlAlchemyDiscogsUnitOfWork(session_factory, task_id=task_id),
        stop=StopController(),
    ).execute(spec.request, existing_task=spec.task)

    assert report.status is TaskStatus.succeeded
    assert report.counters["listing_refreshed"] == 1
    assert report.counters.get("listing_restarted", 0) == force
    assert len(gateway.calls) == len(set(gateway.calls))  # nothing was asked for twice
    assert {15, 23} <= set((await stored(session_factory))["fetched"])  # type: ignore[call-overload]


async def test_refresh_brings_the_roles_an_earlier_run_left_out(
    run: Callable[..., object], session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await run()  # type: ignore[misc]

    await run(replace(REFRESH, all_roles=True))  # type: ignore[misc]

    assert {11, 40} <= set((await stored(session_factory))["fetched"])  # type: ignore[call-overload]


@pytest.mark.parametrize("force", [False, True])
@pytest.mark.parametrize("budget", [1, 2, 3, 4, 5, 7, 11])
async def test_stopping_at_any_point_resumes_without_waste(
    run: Callable[..., object],
    gateway: FakeDiscogsGateway,
    session_factory: async_sessionmaker[AsyncSession],
    budget: int,
    force: bool,
) -> None:
    if force:
        # A completed run exists; the forced run is what gets interrupted.
        await run()  # type: ignore[misc]
    refetched_before = gateway.count("release:")

    first = DiscogsRequest(DiscogsTarget.artist, ARTIST, force=force)
    report, _ = await run(first, limits=RunLimits(max_requests=budget))  # type: ignore[misc]
    runs = 1
    # Re-running the same command is how it resumes; --force only on the first run is enough
    # because the restart itself is recorded.
    while report.status is TaskStatus.partial:
        assert report.stop_reason is StopReason.budget
        report, _ = await run(  # type: ignore[misc]
            DiscogsRequest(DiscogsTarget.artist, ARTIST),
            limits=RunLimits(max_requests=budget),
        )
        runs += 1
        assert runs < 100

    assert report.status is TaskStatus.succeeded
    state = await stored(session_factory)
    assert state["fetched"] == EXPECTED_FETCHED
    assert state["gone"] == [GONE_EDITION]
    if force:
        # Four releases refetched and the gone edition tried once more: no repeats on resume.
        assert gateway.count("release:") - refetched_before == 5
    else:
        assert gateway.count("release:") == 5


@pytest.mark.parametrize("limits", [RunLimits(max_requests=3), RunLimits(max_units=3)])
async def test_a_budget_equal_to_the_work_is_not_a_stop(
    run: Callable[..., object], gateway: FakeDiscogsGateway, limits: RunLimits
) -> None:
    gateway.label_pages[LABEL] = [listing(1, 1, releases=(ListedRelease(id=30),))]
    if limits.max_units:
        gateway.label_pages[LABEL] = build_gateway().label_pages[LABEL]

    report, _ = await run(DiscogsRequest(DiscogsTarget.label, LABEL), limits=limits)  # type: ignore[misc]

    assert report.status is TaskStatus.succeeded
    assert report.stop_reason is None


@pytest.mark.parametrize(("at", "cut"), [("release:31", True), ("release:32", False)])
async def test_an_interrupt_counts_only_when_work_was_left(
    session_factory: async_sessionmaker[AsyncSession],
    gateway: FakeDiscogsGateway,
    monkeypatch: pytest.MonkeyPatch,
    at: str,
    cut: bool,
) -> None:
    stop = StopController()
    record = gateway._call

    def call(key: str) -> None:
        if key == at:
            stop.request(StopReason.interrupted)
        record(key)

    monkeypatch.setattr(gateway, "_call", call)

    report = await ScrapeDiscogsUseCase(
        gateway,
        lambda task_id=None: SqlAlchemyDiscogsUnitOfWork(session_factory, task_id=task_id),
        stop=stop,
    ).execute(DiscogsRequest(DiscogsTarget.label, LABEL))

    assert report.status is (TaskStatus.partial if cut else TaskStatus.succeeded)
    assert report.stop_reason is (StopReason.interrupted if cut else None)


async def test_total_requests_do_not_depend_on_interruptions(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async def total(limits: RunLimits) -> int:
        gateway = build_gateway()
        status = TaskStatus.partial
        while status is TaskStatus.partial:
            stop = StopController(limits, meter=RunMeter(gateway))
            use_case = ScrapeDiscogsUseCase(
                gateway,
                lambda task_id=None: SqlAlchemyDiscogsUnitOfWork(session_factory, task_id=task_id),
                stop=stop,
            )
            report = await use_case.execute(DiscogsRequest(DiscogsTarget.artist, ARTIST))
            status = report.status
        return gateway.request_count

    async def reset() -> None:
        async with session_factory() as session:
            await session.execute(text("TRUNCATE discogs.releases, discogs.masters CASCADE"))
            await session.execute(text("TRUNCATE discogs.sync_state, discogs.artists CASCADE"))
            await session.commit()

    straight = await total(NO_LIMITS)
    await reset()
    sliced = await total(RunLimits(max_requests=1))
    await reset()
    by_units = await total(RunLimits(max_units=1))

    assert sliced == straight
    assert by_units == straight


@pytest.mark.parametrize(
    "key",
    ["artist_page:1:2", "versions:12:2", "artist:1"],
)
async def test_a_crash_at_any_phase_keeps_committed_work_and_resumes(
    run: Callable[..., object],
    gateway: FakeDiscogsGateway,
    session_factory: async_sessionmaker[AsyncSession],
    key: str,
) -> None:
    gateway.failures[key] = ScraperError("boom")

    report, _ = await run()  # type: ignore[misc]

    assert report.status is TaskStatus.failed
    assert report.error == "boom"
    first_calls = list(gateway.calls)
    gateway.failures.clear()

    report, _ = await run()  # type: ignore[misc]

    assert report.status is TaskStatus.succeeded
    assert (await stored(session_factory))["fetched"] == EXPECTED_FETCHED
    # Nothing that completed before the crash was asked for twice, except the failed call.
    redone = [call for call in gateway.calls[len(first_calls) :] if call in first_calls]
    assert redone == [key]


@pytest.mark.parametrize("batch", [1, 2, 10])
async def test_a_failing_release_does_not_block_the_ones_behind_it(
    run: Callable[..., object],
    gateway: FakeDiscogsGateway,
    session_factory: async_sessionmaker[AsyncSession],
    batch: int,
) -> None:
    gateway.failures["release:10"] = ScraperError("boom")

    report, _ = await run(batch=batch)  # type: ignore[misc]

    assert report.status is TaskStatus.partial
    assert report.attempt_counters["releases_failed"] == 1
    assert "releases not fetched: 1" in report.error
    assert (await stored(session_factory))["fetched"] == [12, 20, 22]
    assert gateway.count("release:10") == 1

    gateway.failures.clear()
    report, _ = await run(batch=batch)  # type: ignore[misc]

    assert report.status is TaskStatus.succeeded
    assert (await stored(session_factory))["fetched"] == EXPECTED_FETCHED


async def test_releases_failing_in_a_row_end_the_run(
    run: Callable[..., object], gateway: FakeDiscogsGateway
) -> None:
    ids = range(100, 100 + MAX_CONSECUTIVE_FAILURES + 2)
    gateway.label_pages[LABEL] = [listing(1, 1, releases=tuple(ListedRelease(id=i) for i in ids))]
    gateway.failures = {f"release:{i}": DiscogsApiError(503, "down", "/releases") for i in ids}

    report, _ = await run(DiscogsRequest(DiscogsTarget.label, LABEL))  # type: ignore[misc]

    assert (report.status, report.transient) == (TaskStatus.failed, True)
    assert report.error == "503 /releases: down"
    assert gateway.count("release:") == MAX_CONSECUTIVE_FAILURES


async def test_no_transaction_is_open_during_a_request(
    session_factory: async_sessionmaker[AsyncSession],
    gateway: FakeDiscogsGateway,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A request may wait minutes for the rate limit; locks must not wait with it."""
    open_units = 0

    class CountedUnitOfWork(SqlAlchemyDiscogsUnitOfWork):
        async def __aenter__(self) -> Self:
            nonlocal open_units
            open_units += 1
            return await super().__aenter__()

        async def __aexit__(
            self,
            exc_type: type[BaseException] | None,
            exc: BaseException | None,
            tb: TracebackType | None,
        ) -> None:
            nonlocal open_units
            open_units -= 1
            await super().__aexit__(exc_type, exc, tb)

    during_requests: list[int] = []
    record = gateway._call

    def call(key: str) -> None:
        during_requests.append(open_units)
        record(key)

    monkeypatch.setattr(gateway, "_call", call)

    await ScrapeDiscogsUseCase(
        gateway,
        lambda task_id=None: CountedUnitOfWork(session_factory, task_id=task_id),
        stop=StopController(),
    ).execute(DiscogsRequest(DiscogsTarget.artist, ARTIST))

    assert during_requests
    assert set(during_requests) == {0}


async def test_quota_stops_cleanly_as_partial(
    run: Callable[..., object],
    gateway: FakeDiscogsGateway,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    resets_at = datetime(2026, 12, 19, tzinfo=UTC)
    gateway.failures["release:20"] = QuotaExhaustedError("spent", resets_at=resets_at)

    report, stop = await run()  # type: ignore[misc]

    assert report.status is TaskStatus.partial
    assert report.stop_reason is StopReason.quota
    assert report.error == "spent"
    assert (stop.check(), stop.resets_at) == (StopReason.quota, resets_at)
    assert (await stored(session_factory))["fetched"] == [10, 12]


async def test_an_unknown_artist_fails_before_writing_anything(
    run: Callable[..., object],
    gateway: FakeDiscogsGateway,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    gateway.failures["artist:1"] = ScraperError("404 /artists/1: not found")

    report, _ = await run()  # type: ignore[misc]

    assert report.status is TaskStatus.failed
    assert (await stored(session_factory))["links"] == []


async def test_a_listing_that_shrinks_while_paging_still_completes(
    run: Callable[..., object],
    gateway: FakeDiscogsGateway,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    pages = gateway.artist_pages[ARTIST]
    gateway.artist_pages[ARTIST] = [
        replace(page, total_pages=3) for page in pages
    ]  # claims a third page that no longer exists

    report, _ = await run()  # type: ignore[misc]

    assert report.status is TaskStatus.succeeded
    assert (await stored(session_factory))["fetched"] == EXPECTED_FETCHED


OTHER_ARTIST = 2


def share_the_master(gateway: FakeDiscogsGateway) -> DiscogsRequest:
    """Add a second artist whose listing holds nothing but the first one's master."""
    gateway.artists[OTHER_ARTIST] = DiscogsArtist(id=OTHER_ARTIST, name="Other")
    gateway.artist_pages[OTHER_ARTIST] = [
        listing(1, 1, masters=(ListedMaster(id=MASTER, role="TrackAppearance"),))
    ]
    return DiscogsRequest(DiscogsTarget.artist, OTHER_ARTIST, all_roles=True)


async def listed_for(
    session_factory: async_sessionmaker[AsyncSession], target_id: int
) -> dict[int, str]:
    async with session_factory() as session:
        rows = await session.execute(
            select(DiscogsReleaseListingRow.release_id, DiscogsReleaseListingRow.role).where(
                DiscogsReleaseListingRow.target_id == target_id
            )
        )
        return dict(rows.tuples().all())


# Requests of the first artist: 1 artist, 2 listing pages, 2 version pages, then releases.
@pytest.mark.parametrize("budget", [4, 5])
async def test_a_shared_master_gives_its_editions_to_every_artist_that_lists_it(
    run: Callable[..., object],
    gateway: FakeDiscogsGateway,
    session_factory: async_sessionmaker[AsyncSession],
    budget: int,
) -> None:
    second = share_the_master(gateway)
    first, _ = await run(limits=RunLimits(max_requests=budget))  # type: ignore[misc]
    assert first.status is TaskStatus.partial
    assert gateway.count("release:") == 0

    report, _ = await run(second)  # type: ignore[misc]

    assert report.status is TaskStatus.succeeded
    assert await listed_for(session_factory, OTHER_ARTIST) == dict.fromkeys(
        (20, GONE_EDITION, 22), "TrackAppearance"
    )
    assert (await stored(session_factory))["fetched"] == [20, 22]
    assert report.counters["releases_shared"] == (2 if budget == 4 else 3)
    # Listed by the other walk, so members of this task as well, stored by it or not.
    async with session_factory() as session:
        linked = await session.execute(
            select(DiscogsTaskEntityRow.entity_id, DiscogsTaskEntityRow.role).where(
                DiscogsTaskEntityRow.task_id == report.task_id,
                DiscogsTaskEntityRow.entity_type == "release",
            )
        )
        assert dict(linked.tuples().all()) == dict.fromkeys((20, GONE_EDITION, 22), "member")


async def test_a_rerun_repairs_a_target_stored_without_its_shared_editions(
    run: Callable[..., object],
    gateway: FakeDiscogsGateway,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    second = share_the_master(gateway)
    await run()  # type: ignore[misc]
    await run(second)  # type: ignore[misc]
    async with session_factory() as session:  # what an earlier version left behind
        await session.execute(
            text("DELETE FROM discogs.release_listings WHERE target_id = :id"),
            {"id": OTHER_ARTIST},
        )
        await session.commit()
    spent = gateway.request_count

    report, _ = await run(second)  # type: ignore[misc]

    assert set(await listed_for(session_factory, OTHER_ARTIST)) == {20, GONE_EDITION, 22}
    assert report.counters == {"releases_shared": 3}
    assert gateway.request_count == spent  # the first artist has fetched them
    again, _ = await run(second)  # type: ignore[misc]
    assert again.counters == {}


async def test_a_listing_that_breaks_off_is_reported_and_closed(
    run: Callable[..., object], gateway: FakeDiscogsGateway
) -> None:
    first = gateway.label_pages[LABEL][0]
    gateway.label_pages[LABEL] = [replace(first, total_pages=5)]

    report, _ = await run(DiscogsRequest(DiscogsTarget.label, LABEL))  # type: ignore[misc]

    assert report.status is TaskStatus.partial
    assert report.stop_reason is None
    assert report.attempt_counters["listing_pages_missing"] == 4
    assert report.counters["releases_fetched"] == 2  # what was listed is collected
    assert "4" in report.error
    assert "--refresh" in report.error
    again, _ = await run(DiscogsRequest(DiscogsTarget.label, LABEL))  # type: ignore[misc]
    assert again.status is TaskStatus.succeeded
    assert gateway.count("label_page:") == 2


async def test_the_announced_size_of_a_listing_survives_a_stop(
    run: Callable[..., object], gateway: FakeDiscogsGateway
) -> None:
    first = gateway.label_pages[LABEL][0]
    gateway.label_pages[LABEL] = [replace(first, total_pages=5)]
    request = DiscogsRequest(DiscogsTarget.label, LABEL)
    await run(request, limits=RunLimits(max_requests=2))  # type: ignore[misc]
    assert gateway.count("label_page:") == 1

    report, _ = await run(request)  # type: ignore[misc]

    assert report.status is TaskStatus.partial
    assert report.attempt_counters["listing_pages_missing"] == 4


async def test_a_listing_with_no_first_page_is_reported(
    run: Callable[..., object], gateway: FakeDiscogsGateway
) -> None:
    gateway.label_pages[LABEL] = []

    report, _ = await run(DiscogsRequest(DiscogsTarget.label, LABEL))  # type: ignore[misc]

    assert report.status is TaskStatus.partial
    assert report.attempt_counters["listing_pages_missing"] == 1


async def test_versions_that_break_off_are_reported_and_a_shorter_list_is_not(
    run: Callable[..., object],
    gateway: FakeDiscogsGateway,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    pages = gateway.versions[MASTER]
    gateway.versions[MASTER] = [replace(pages[0], total_pages=4), replace(pages[1], total_pages=4)]

    report, _ = await run()  # type: ignore[misc]

    assert report.status is TaskStatus.partial
    assert report.attempt_counters["listing_pages_missing"] == 2
    async with session_factory() as session:
        master = await session.get(DiscogsMasterRow, MASTER)
    assert master is not None
    assert master.versions_completed_at is not None

    async with SqlAlchemyDiscogsUnitOfWork(session_factory) as uow:
        await uow.discogs.reset_sync_state(DiscogsTarget.artist, ARTIST)
        await uow.commit()
    gateway.versions[MASTER] = [replace(page, total_pages=3) for page in pages]

    report, _ = await run()  # type: ignore[misc]

    assert report.status is TaskStatus.succeeded
    assert "listing_pages_missing" not in report.attempt_counters


async def test_missing_pages_are_named_next_to_what_else_ended_the_run(
    run: Callable[..., object], gateway: FakeDiscogsGateway
) -> None:
    gateway.label_pages[LABEL] = [replace(gateway.label_pages[LABEL][0], total_pages=5)]
    gateway.failures["release:30"] = ScraperError("boom")
    gateway.failures["release:31"] = QuotaExhaustedError("spent")

    report, _ = await run(DiscogsRequest(DiscogsTarget.label, LABEL))  # type: ignore[misc]

    assert report.stop_reason is StopReason.quota
    assert report.error.startswith("spent")
    assert "listing pages" in report.error


@respx.mock
async def test_values_no_column_can_hold_do_not_stop_the_queue(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """The real gateway on answers people can type: Discogs checks few of its fields."""
    api = "https://api.discogs.com"
    listed = [{"id": 30, "title": "A\x00", "year": 99999}, {"id": 31, "title": "B"}]
    odd = {
        "id": 30,
        "title": "A\x00",
        "year": 99999,
        "master_id": 10**20,
        "artists": [{"id": 10**20, "name": "Band\x00"}],
        "labels": [{"id": 10**20, "name": "Label"}],
        "formats": [
            {"name": "CD", "qty": "²", "descriptions": ["Al\x00bum"]},
            {"name": "CD", "qty": 10**12},
            {"name": "CD", "qty": "9" * 5000},
        ],
        "tracklist": [
            {"title": "One", "duration": "²:00"},
            {"title": "Two", "duration": "99999999:00:00"},
            {"title": "Three", "duration": "9" * 5000},
        ],
        "no\x00te": {"deep": ["\x00"]},
    }
    respx.get(f"{api}/labels/7").respond(json={"id": 7, "name": "Label"})
    respx.get(f"{api}/labels/7/releases").respond(
        json={"pagination": {"page": 1, "pages": 1}, "releases": listed}
    )
    respx.get(f"{api}/releases/30").respond(json=odd)
    respx.get(f"{api}/releases/31").respond(json={"id": 31, "title": "B"})

    async with httpx.AsyncClient() as http:
        client = DiscogsHttpClient(http, make_discogs_settings(), bucket=AsyncTokenBucket(1000.0))
        report = await ScrapeDiscogsUseCase(
            DiscogsApiGateway(client),
            lambda task_id=None: SqlAlchemyDiscogsUnitOfWork(session_factory, task_id=task_id),
            stop=StopController(),
        ).execute(DiscogsRequest(DiscogsTarget.label, LABEL))

    assert report.status is TaskStatus.succeeded
    assert report.counters["releases_fetched"] == 2
    async with SqlAlchemyDiscogsUnitOfWork(session_factory) as uow:
        release = await uow.discogs.get_release(30)
    assert release is not None
    assert (release.title, release.year, release.master_id) == ("A", None, None)
    assert [(a.name, a.artist_id) for a in release.artists] == [("Band", None)]
    assert [f.qty for f in release.formats] == [None, None, None]
    assert release.formats[0].descriptions == ("Album",)
    async with session_factory() as session:
        seconds = await session.scalars(select(DiscogsReleaseTrackRow.duration_seconds))
        assert list(seconds) == [None, None, None]
        raw = await session.scalar(
            select(DiscogsRawPayloadRow.payload).where(DiscogsRawPayloadRow.entity_id == 30)
        )
    assert raw is not None
    assert raw["note"] == {"deep": [""]}
    assert raw["year"] == 99999  # otherwise as Discogs sent it


async def test_label_run_lists_and_fetches_without_roles(
    run: Callable[..., object],
    gateway: FakeDiscogsGateway,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    report, _ = await run(DiscogsRequest(DiscogsTarget.label, LABEL))  # type: ignore[misc]

    assert report.status is TaskStatus.succeeded
    assert report.counters["releases_fetched"] == 3
    assert (await stored(session_factory))["fetched"] == [30, 31, 32]
    again, _ = await run(DiscogsRequest(DiscogsTarget.label, LABEL))  # type: ignore[misc]
    assert again.counters == {}
    assert gateway.count("label:") == 1


async def test_raw_payloads_follow_the_setting(
    run: Callable[..., object], session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await run(DiscogsRequest(DiscogsTarget.artist, ARTIST, store_raw_payloads=False))  # type: ignore[misc]
    async with session_factory() as session:
        assert await session.scalar(select(func.count()).select_from(DiscogsRawPayloadRow)) == 0

    await run(DiscogsRequest(DiscogsTarget.artist, ARTIST, force=True))  # type: ignore[misc]
    async with session_factory() as session:
        assert await session.scalar(select(func.count()).select_from(DiscogsRawPayloadRow)) > 0  # type: ignore[operator]


async def test_nothing_is_written_to_the_spotify_schema(
    run: Callable[..., object], session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await run()  # type: ignore[misc]
    await run(DiscogsRequest(DiscogsTarget.label, LABEL))  # type: ignore[misc]

    async with session_factory() as session:
        tables = (
            await session.scalars(
                text("SELECT tablename FROM pg_tables WHERE schemaname = 'spotify'")
            )
        ).all()
        assert tables
        for table in tables:
            assert await session.scalar(text(f"SELECT count(*) FROM spotify.{table}")) == 0, table  # noqa: S608


async def test_master_row_is_not_overwritten_by_a_stub(
    run: Callable[..., object], session_factory: async_sessionmaker[AsyncSession]
) -> None:
    async with SqlAlchemyDiscogsUnitOfWork(session_factory) as uow:
        await uow.discogs.upsert_masters([DiscogsMaster(id=MASTER, title="Known", year=1999)])
        await uow.commit()

    await run()  # type: ignore[misc]

    async with session_factory() as session:
        master = await session.get(DiscogsMasterRow, MASTER)
    assert master is not None
    assert master.title == "Known"
    assert not master.is_stub


async def test_progress_counts_the_releases_earlier_attempts_fetched(
    session_factory: async_sessionmaker[AsyncSession], gateway: FakeDiscogsGateway
) -> None:
    def scrape(progress: RecordingProgress, limits: RunLimits) -> ScrapeDiscogsUseCase:
        return ScrapeDiscogsUseCase(
            gateway,
            lambda task_id=None: SqlAlchemyDiscogsUnitOfWork(session_factory, task_id=task_id),
            stop=StopController(limits, meter=RunMeter(gateway)),
            progress=progress,
        )

    request = DiscogsRequest(DiscogsTarget.label, LABEL)
    first, second = RecordingProgress(), RecordingProgress()
    report = await scrape(first, RunLimits(max_units=1)).execute(request)
    async with session_factory() as session:
        row = await session.get(TaskRow, report.task_id)
    assert row is not None

    await scrape(second, NO_LIMITS).execute(request, existing_task=mappers.to_task(row))

    assert first.calls == [("total", 3), ("advance", 1)]
    assert second.calls == [("total", 3), ("advance", 1), ("advance", 1), ("advance", 1)]
