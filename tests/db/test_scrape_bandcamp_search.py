"""Bandcamp name searches: all releases of an artist or label account in a real database."""

from collections.abc import Callable

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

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
from tests.db import test_scrape_bandcamp as account_case
from uyecat.app.scrape_bandcamp import (
    BandcampArtistRequest,
    BandcampLabelRequest,
    BandcampReport,
    ScrapeBandcampUseCase,
)
from uyecat.app.stop import NO_LIMITS, StopController
from uyecat.domain.bandcamp import (
    BandcampAccount,
    BandcampEntityType,
    BandcampListingPage,
    BandcampSearchHit,
)
from uyecat.domain.models import TaskEntityRole, TaskKind, TaskStatus
from uyecat.infra.db.bandcamp.models import (
    BandcampAccountRow,
    BandcampReleaseRow,
    BandcampTaskEntityRow,
)
from uyecat.infra.db.bandcamp.uow import SqlAlchemyBandcampUnitOfWork
from uyecat.infra.db.models import TaskRow

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]


def artist_world() -> FakeBandcamp:
    return FakeBandcamp(
        account=BandcampAccount(
            id=LABEL_ID,
            host="label.example.com",
            name="Artist Name",
            location="UK",
        ),
        pages=[
            BandcampListingPage(
                releases=(listed(ALBUM, 5),),
                has_more=False,
                total_pages=1,
            )
        ],
        releases={
            (ALBUM, 5): full(ALBUM, 5, account_id=LABEL_ID, title="Own album"),
            (ALBUM, 20): full(ALBUM, 20, account_id=BAND_ID, title="External album"),
            (TRACK, 30): full(TRACK, 30, account_id=BAND_ID, title="External track"),
        },
        search_hits={
            "Artist Name": [
                BandcampSearchHit(
                    BandcampEntityType.account,
                    LABEL_ID,
                    "Artist Name",
                    ACCOUNT_URL,
                ),
                BandcampSearchHit(
                    BandcampEntityType.album,
                    5,
                    "Own album",
                    release_url(ALBUM, 5),
                    account_id=LABEL_ID,
                    account_name="Artist Name",
                ),
                BandcampSearchHit(
                    BandcampEntityType.album,
                    20,
                    "External album",
                    release_url(ALBUM, 20),
                    account_id=BAND_ID,
                    account_name="Artist Name",
                ),
                BandcampSearchHit(
                    BandcampEntityType.album,
                    21,
                    "Somebody else",
                    release_url(ALBUM, 21),
                    account_id=BAND_ID,
                    account_name="Other Artist",
                ),
                BandcampSearchHit(
                    BandcampEntityType.track,
                    30,
                    "External track",
                    release_url(TRACK, 30),
                    account_id=BAND_ID,
                    account_name="Artist Name",
                ),
                BandcampSearchHit(
                    BandcampEntityType.track,
                    31,
                    "Album track",
                    release_url(TRACK, 31),
                    account_id=BAND_ID,
                    account_name="Artist Name",
                    album_id=20,
                ),
                BandcampSearchHit(
                    BandcampEntityType.track,
                    5,
                    "Own standalone track",
                    release_url(TRACK, 5),
                    account_id=LABEL_ID,
                    account_name="Artist Name",
                ),
            ]
        },
    )


@pytest.fixture
def run_artist(
    session_factory: async_sessionmaker[AsyncSession],
) -> Callable[[FakeBandcamp, str], object]:
    async def go(world: FakeBandcamp, name: str = "Artist Name") -> BandcampReport:
        use_case = ScrapeBandcampUseCase(
            world,
            world,
            lambda task_id=None: SqlAlchemyBandcampUnitOfWork(session_factory, task_id=task_id),
            stop=StopController(NO_LIMITS, meter=account_case.RunMeter(world)),
        )
        return await use_case.execute_artist(BandcampArtistRequest(name))

    return go


@pytest.fixture
def run_label(
    session_factory: async_sessionmaker[AsyncSession],
) -> Callable[[FakeBandcamp, str], object]:
    async def go(world: FakeBandcamp, name: str = "Label") -> BandcampReport:
        use_case = ScrapeBandcampUseCase(
            world,
            world,
            lambda task_id=None: SqlAlchemyBandcampUnitOfWork(session_factory, task_id=task_id),
            stop=StopController(NO_LIMITS, meter=account_case.RunMeter(world)),
        )
        return await use_case.execute_label(BandcampLabelRequest(name))

    return go


async def release_keys(
    session_factory: async_sessionmaker[AsyncSession],
) -> list[tuple[str, int, str, int]]:
    async with session_factory() as session:
        rows = (
            await session.execute(
                select(
                    BandcampReleaseRow.item_type,
                    BandcampReleaseRow.id,
                    BandcampReleaseRow.title,
                    BandcampReleaseRow.account_id,
                ).order_by(BandcampReleaseRow.item_type, BandcampReleaseRow.id)
            )
        ).all()
        return [tuple(row) for row in rows]


async def test_artist_by_name_collects_own_and_external_releases(
    run_artist: Callable[..., object], session_factory: async_sessionmaker[AsyncSession]
) -> None:
    world = artist_world()

    report: BandcampReport = await run_artist(world)  # type: ignore[misc]

    assert report.status is TaskStatus.succeeded
    assert (report.kind, report.url, report.account_id) == ("artist", "Artist Name", LABEL_ID)
    assert report.counters == {
        "account_fetched": 1,
        "listing_pages": 1,
        "releases_listed": 1,
        "releases_fetched": 3,
    }
    assert world.count("search:") == 3  # accounts, albums, tracks
    assert world.count("release:") == 3  # own album, external album, standalone track
    assert await release_keys(session_factory) == [
        ("album", 5, "Own album", LABEL_ID),
        ("album", 20, "External album", BAND_ID),
        ("track", 30, "External track", BAND_ID),
    ]
    async with session_factory() as session:
        accounts = {
            row.id: (row.is_stub, row.name)
            for row in (await session.scalars(select(BandcampAccountRow))).all()
        }
    assert accounts == {LABEL_ID: (False, "Artist Name"), BAND_ID: (True, "")}


async def test_artist_task_keeps_target_and_member_provenance(
    run_artist: Callable[..., object], session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await run_artist(artist_world())  # type: ignore[misc]

    async with session_factory() as session:
        rows = (await session.scalars(select(BandcampTaskEntityRow))).all()
    links = {(row.entity_type, row.entity_id): row.role for row in rows}
    assert links[("account", LABEL_ID)] == TaskEntityRole.target
    assert links[("album", 5)] == TaskEntityRole.member
    assert links[("album", 20)] == TaskEntityRole.member
    assert links[("track", 30)] == TaskEntityRole.member


async def test_label_by_name_collects_the_whole_account_listing(
    run_label: Callable[..., object], session_factory: async_sessionmaker[AsyncSession]
) -> None:
    world = account_case.build_world()
    world.search_hits["Label"] = [
        BandcampSearchHit(
            BandcampEntityType.account,
            LABEL_ID,
            "Label",
            ACCOUNT_URL,
            is_label=True,
        )
    ]

    report: BandcampReport = await run_label(world)  # type: ignore[misc]

    assert report.status is TaskStatus.succeeded
    assert (report.kind, report.url, report.account_id) == ("label", "Label", LABEL_ID)
    assert report.counters == {
        "account_fetched": 1,
        "listing_pages": 2,
        "releases_listed": 6,
        "releases_fetched": 3,
        "releases_gone": 2,
    }
    assert world.count("search:") == 1
    assert [key[:2] for key in await release_keys(session_factory)] == [
        ("album", 5),
        ("album", 6),
        ("album", 7),
        ("album", 8),
        ("track", 5),
    ]


@pytest.mark.parametrize(
    ("request_factory", "message"),
    [
        (BandcampArtistRequest, "no Bandcamp artist named"),
        (BandcampLabelRequest, "no Bandcamp label named"),
    ],
)
async def test_an_unknown_name_fails_its_task(
    run_artist: Callable[..., object],
    run_label: Callable[..., object],
    session_factory: async_sessionmaker[AsyncSession],
    request_factory: type[BandcampArtistRequest] | type[BandcampLabelRequest],
    message: str,
) -> None:
    world = FakeBandcamp()
    run = run_artist if request_factory is BandcampArtistRequest else run_label

    report: BandcampReport = await run(world, "Nobody")  # type: ignore[misc]

    assert report.status is TaskStatus.failed
    assert message in (report.error or "")
    assert report.task_id is not None
    assert await release_keys(session_factory) == []


async def test_artist_resume_dispatch_knows_the_new_request(
    run_artist: Callable[..., object], session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await run_artist(artist_world())  # type: ignore[misc]

    async with session_factory() as session:
        task = (await session.scalars(select(TaskRow))).one()
    assert (task.source, task.kind, task.target) == ("bandcamp", TaskKind.artist, "Artist Name")
    assert task.status is TaskStatus.succeeded
    assert task.counters["releases_fetched"] == 3
    assert task.counters["requests"] == 8
