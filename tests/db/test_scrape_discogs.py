"""The Discogs use case against a real database and a canned gateway."""

from collections.abc import Callable

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from spotify_scraper.app.scrape_discogs import (
    DiscogsReport,
    DiscogsRequest,
    ScrapeDiscogsUseCase,
)
from spotify_scraper.app.stop import NO_LIMITS, RunLimits, StopController, StopReason
from spotify_scraper.domain.discogs import (
    DiscogsArtist,
    DiscogsLabel,
    DiscogsMaster,
    DiscogsRelease,
    DiscogsTarget,
    ListedMaster,
    ListedRelease,
    ReleaseArtist,
)
from spotify_scraper.domain.errors import QuotaExhaustedError, ScraperError
from spotify_scraper.domain.models import TaskStatus
from spotify_scraper.infra.db.discogs.models import (
    DiscogsMasterRow,
    DiscogsRawPayloadRow,
    DiscogsReleaseListingRow,
    DiscogsReleaseRow,
)
from spotify_scraper.infra.db.discogs.uow import SqlAlchemyDiscogsUnitOfWork
from tests.app.fakes_discogs import FakeDiscogsGateway, listing

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

ARTIST = 1
LABEL = 7
# Master 12 and release 12 are different things that happen to share a number.
MASTER = 12
SECOND_MASTER = 13
GONE_EDITION = 21
GONE_MASTER = 14


def rel(release_id: int, title: str = "") -> DiscogsRelease:
    return DiscogsRelease(
        id=release_id,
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
            **{i: rel(i) for i in (10, 11, 20, 22, 30, 31, 32, 40)},
            12: rel(12, "Release twelve"),
        },
        masters={},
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
    ["artist_page:1:2", "versions:12:2", "release:22", "release:10", "artist:1"],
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


async def test_a_batch_keeps_the_releases_fetched_before_the_failure(
    run: Callable[..., object],
    gateway: FakeDiscogsGateway,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    gateway.failures["release:22"] = ScraperError("boom")

    await run(batch=10)  # type: ignore[misc]

    assert (await stored(session_factory))["fetched"] == [10, 12, 20]


async def test_quota_stops_cleanly_as_partial(
    run: Callable[..., object],
    gateway: FakeDiscogsGateway,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    gateway.failures["release:20"] = QuotaExhaustedError("spent")

    report, stop = await run()  # type: ignore[misc]

    assert report.status is TaskStatus.partial
    assert report.stop_reason is StopReason.quota
    assert report.error == "spent"
    assert stop.check() is StopReason.quota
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
        pages[0].__class__(
            page=1, total_pages=3, releases=pages[0].releases, masters=pages[0].masters
        ),
        pages[1].__class__(
            page=2, total_pages=3, releases=pages[1].releases, masters=pages[1].masters
        ),
    ]  # claims a third page that no longer exists

    report, _ = await run()  # type: ignore[misc]

    assert report.status is TaskStatus.succeeded
    assert (await stored(session_factory))["fetched"] == EXPECTED_FETCHED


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
