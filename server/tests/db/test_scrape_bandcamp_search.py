"""Bandcamp name searches: all releases of an artist or label account in a real database."""

from collections.abc import Callable
from dataclasses import replace

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.app.fakes_bandcamp import (
    ACCOUNT_URL,
    ALBUM,
    BAND_ID,
    LABEL_ID,
    OTHER_URL,
    TRACK,
    FakeBandcamp,
    full,
    listed,
    release_url,
)
from tests.db import (
    test_scrape_bandcamp as account_case,
)
from uyecat.app.dto import (
    ScrapeRequest,
)
from uyecat.app.scrape_bandcamp import (
    SEARCH_RESULT_CAPS,
    BandcampAccountRequest,
    BandcampArtistRequest,
    BandcampLabelRequest,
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
    BandcampEntityType,
    BandcampListingPage,
    BandcampSearchHit,
    BandcampSearchPage,
)
from uyecat.domain.errors import (
    BandcampBlockedError,
    BandcampError,
    BandcampParseError,
    QuotaExhaustedError,
)
from uyecat.domain.models import (
    TaskEntityRole,
    TaskKind,
    TaskStatus,
)
from uyemanager.app.resume import (
    BandcampResumeSpec,
    prepare_resume,
)
from uyemanager.infra.db.bandcamp.models import (
    BandcampAccountRow,
    BandcampReleaseRow,
    BandcampTaskEntityRow,
)
from uyemanager.infra.db.bandcamp.uow import (
    SqlAlchemyBandcampUnitOfWork,
)
from uyemanager.infra.db.models import (
    TaskRow,
)
from uyemanager.infra.db.uow import (
    SqlAlchemyUnitOfWork,
)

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
            (ALBUM, 20): full(
                ALBUM,
                20,
                account_id=BAND_ID,
                url=release_url(ALBUM, 20, OTHER_URL),
                title="External album",
            ),
            (TRACK, 30): full(
                TRACK,
                30,
                account_id=BAND_ID,
                url=release_url(TRACK, 30, OTHER_URL),
                title="External track",
            ),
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
                    account_name="Artist Name",
                ),
                BandcampSearchHit(
                    BandcampEntityType.album,
                    20,
                    "External album",
                    release_url(ALBUM, 20, OTHER_URL),
                    account_name="Artist Name",
                ),
                BandcampSearchHit(
                    BandcampEntityType.album,
                    21,
                    "Somebody else",
                    release_url(ALBUM, 21, OTHER_URL),
                    account_name="Other Artist",
                ),
                BandcampSearchHit(
                    BandcampEntityType.track,
                    30,
                    "External track",
                    release_url(TRACK, 30, OTHER_URL),
                    account_name="Artist Name",
                ),
                BandcampSearchHit(
                    BandcampEntityType.track,
                    31,
                    "Album track",
                    release_url(TRACK, 31, OTHER_URL),
                    account_name="Artist Name",
                    album_id=20,
                ),
                BandcampSearchHit(
                    BandcampEntityType.track,
                    5,
                    "Own standalone track",
                    release_url(TRACK, 5),
                    account_name="Artist Name",
                ),
            ]
        },
    )


@pytest.fixture
def run_artist(
    session_factory: async_sessionmaker[AsyncSession],
) -> Callable[..., object]:
    async def go(
        world: FakeBandcamp,
        name: str = "Artist Name",
        *,
        strict: bool = False,
        with_features: bool = False,
        force: bool = False,
        limits: RunLimits = NO_LIMITS,
    ) -> BandcampReport:
        use_case = ScrapeBandcampUseCase(
            world,
            world,
            lambda task_id=None: SqlAlchemyBandcampUnitOfWork(session_factory, task_id=task_id),
            stop=StopController(limits, meter=account_case.RunMeter(world)),
        )
        return await use_case.execute_artist(
            BandcampArtistRequest(name, strict=strict, with_features=with_features, force=force)
        )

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
        "external_releases": 2,
        "search_hits": 7,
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


async def test_artist_search_follows_all_result_pages(
    run_artist: Callable[..., object], session_factory: async_sessionmaker[AsyncSession]
) -> None:
    world = artist_world()
    world.releases[(ALBUM, 22)] = full(
        ALBUM, 22, account_id=BAND_ID, url=release_url(ALBUM, 22, OTHER_URL), title="Page Two Album"
    )
    world.search_pages[("Artist Name", "album")] = (
        BandcampSearchPage(
            hits=(
                BandcampSearchHit(
                    BandcampEntityType.album,
                    20,
                    "External album",
                    release_url(ALBUM, 20, OTHER_URL),
                    account_name="Artist Name",
                ),
            ),
            has_more=True,
            total_pages=2,
        ),
        BandcampSearchPage(
            hits=(
                BandcampSearchHit(
                    BandcampEntityType.album,
                    22,
                    "Page Two Album",
                    release_url(ALBUM, 22, OTHER_URL),
                    account_name="Artist Name",
                ),
            ),
            has_more=False,
            total_pages=2,
        ),
    )

    report: BandcampReport = await run_artist(world)  # type: ignore[misc]

    assert report.status is TaskStatus.succeeded
    assert report.search_capped is False
    assert world.count("search:Artist Name:album") == 2
    assert ("album", 22, "Page Two Album", BAND_ID) in await release_keys(session_factory)


def paged(hits: list[BandcampSearchHit]) -> tuple[BandcampSearchPage, ...]:
    """Serve *hits* eighteen to a page, as Bandcamp does."""
    chunks = [tuple(hits[start : start + 18]) for start in range(0, len(hits), 18)]
    return tuple(
        BandcampSearchPage(hits=chunk, has_more=number < len(chunks), total_pages=len(chunks))
        for number, chunk in enumerate(chunks, start=1)
    )


def strangers(kind: BandcampEntityType, count: int) -> list[BandcampSearchHit]:
    return [
        BandcampSearchHit(
            kind,
            1000 + index,
            f"Other {index}",
            f"https://other{index}.example.com",
            account_name=f"Other {index}",
        )
        for index in range(count)
    ]


@pytest.mark.parametrize("short_by", [0, 1])
@pytest.mark.parametrize("kind", list(BandcampEntityType))
async def test_a_search_is_capped_once_all_its_pages_reach_the_cap(
    run_artist: Callable[..., object], kind: BandcampEntityType, short_by: int
) -> None:
    world = artist_world()
    own = [hit for hit in world.search_hits["Artist Name"] if hit.kind is kind]
    filler = strangers(kind, SEARCH_RESULT_CAPS[kind] - short_by - len(own))
    world.search_pages[("Artist Name", kind.value)] = paged(own + filler)

    report: BandcampReport = await run_artist(world)  # type: ignore[misc]

    assert report.status is TaskStatus.succeeded
    assert report.counters.get("searches_capped", 0) == 1 - short_by
    assert report.search_capped is not bool(short_by)
    assert report.as_dict()["search_capped"] is not bool(short_by)


@pytest.mark.parametrize("searched", ["account", "album"])
async def test_a_stop_between_search_pages_saves_no_part_of_the_search(
    session_factory: async_sessionmaker[AsyncSession], searched: str
) -> None:
    world = artist_world()
    kind = BandcampEntityType(searched)
    own = [hit for hit in world.search_hits["Artist Name"] if hit.kind is kind]
    world.search_pages[("Artist Name", searched)] = paged(own + strangers(kind, 30))
    stop = StopController(NO_LIMITS, meter=account_case.RunMeter(world))
    world.on_search = lambda _: stop.request(StopReason.interrupted) if searching() else None

    def searching() -> bool:
        return world.calls[-1] == f"search:Artist Name:{searched}"

    def use_case(stop: StopController) -> ScrapeBandcampUseCase:
        return ScrapeBandcampUseCase(
            world,
            world,
            lambda task_id=None: SqlAlchemyBandcampUnitOfWork(session_factory, task_id=task_id),
            stop=stop,
        )

    first = await use_case(stop).execute_artist(BandcampArtistRequest("Artist Name"))

    assert (first.status, first.stop_reason) == (TaskStatus.partial, StopReason.interrupted)
    assert world.count(f"search:Artist Name:{searched}:page=2") == 0
    async with session_factory() as session:
        params = (await session.scalars(select(TaskRow))).one().params
    assert "artist_releases" not in params
    assert ("resolved_account_url" in params) is (searched != "account")

    assert first.task_id is not None
    spec = await prepare_resume(
        lambda _=None: SqlAlchemyUnitOfWork(session_factory),
        first.task_id,
        False,
        ScrapeRequest(reference=""),
    )
    assert isinstance(spec, BandcampResumeSpec)
    assert isinstance(spec.request, BandcampArtistRequest)
    world.on_search = None
    again = StopController(NO_LIMITS, meter=account_case.RunMeter(world))

    second = await use_case(again).execute_artist(spec.request, existing_task=spec.task)

    assert second.status is TaskStatus.succeeded
    assert world.count(f"search:Artist Name:{searched}:page=2") == 1
    assert [row[:2] for row in await release_keys(session_factory)] == [
        ("album", 5),
        ("album", 20),
        ("track", 30),
    ]


@pytest.mark.parametrize(
    ("limit", "interrupted", "requests", "expected"),
    [(10, False, 1, 10), (20, False, 2, 20), (None, False, 3, 54), (None, True, 1, 18)],
)
async def test_preview_reads_no_more_pages_than_it_needs(
    session_factory: async_sessionmaker[AsyncSession],
    limit: int | None,
    interrupted: bool,
    requests: int,
    expected: int,
) -> None:
    world = artist_world()
    world.search_pages[("Artist Name", "account")] = paged(
        strangers(BandcampEntityType.account, 54)
    )
    stop = StopController(NO_LIMITS, meter=account_case.RunMeter(world))
    if interrupted:
        stop.request(StopReason.interrupted)
    use_case = ScrapeBandcampUseCase(
        world,
        world,
        lambda task_id=None: SqlAlchemyBandcampUnitOfWork(session_factory, task_id=task_id),
        stop=stop,
    )

    hits = await use_case.search_accounts("Artist Name", limit=limit)

    assert (len(hits), world.request_count) == (expected, requests)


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
        "search_hits": 1,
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
    request_factory: type[BandcampArtistRequest | BandcampLabelRequest],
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


async def test_preview_search_returns_only_account_hits(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    world = artist_world()
    use_case = ScrapeBandcampUseCase(
        world,
        world,
        lambda task_id=None: SqlAlchemyBandcampUnitOfWork(session_factory, task_id=task_id),
        stop=StopController(NO_LIMITS, meter=account_case.RunMeter(world)),
    )

    hits = await use_case.search_accounts("Artist Name")

    assert [(hit.kind, hit.id) for hit in hits] == [(BandcampEntityType.account, LABEL_ID)]
    assert await release_keys(session_factory) == []


async def test_search_resolution_and_hits_are_saved_in_task_params(
    run_artist: Callable[..., object], session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await run_artist(artist_world())  # type: ignore[misc]

    async with session_factory() as session:
        task = (await session.scalars(select(TaskRow))).one()
    assert task.params["resolved_account_id"] == LABEL_ID
    assert task.params["resolved_account_url"] == ACCOUNT_URL
    assert [item["id"] for item in task.params["artist_releases"]] == [20, 30]


async def test_exact_name_match_can_be_required(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    world = artist_world()
    world.search_hits["Artist Name"].insert(
        0,
        BandcampSearchHit(
            BandcampEntityType.account,
            999,
            "Artist Name Tribute",
            "https://tribute.example.com",
        ),
    )
    use_case = ScrapeBandcampUseCase(
        world,
        world,
        lambda task_id=None: SqlAlchemyBandcampUnitOfWork(session_factory, task_id=task_id),
        stop=StopController(NO_LIMITS, meter=account_case.RunMeter(world)),
    )

    report = await use_case.execute_artist(BandcampArtistRequest("Artist Name", exact=True))

    assert report.status is TaskStatus.succeeded
    assert report.account_id == LABEL_ID


async def test_unknown_exact_name_fails_before_storing(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    world = artist_world()
    use_case = ScrapeBandcampUseCase(
        world,
        world,
        lambda task_id=None: SqlAlchemyBandcampUnitOfWork(session_factory, task_id=task_id),
        stop=StopController(NO_LIMITS, meter=account_case.RunMeter(world)),
    )

    report = await use_case.execute_artist(BandcampArtistRequest("Artist", exact=True))

    assert report.status is TaskStatus.failed
    assert "no Bandcamp artist named" in (report.error or "")
    assert await release_keys(session_factory) == []


async def test_resume_reuses_the_saved_account_resolution_without_searching_again(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    world = artist_world()

    def use_case(limits: RunLimits) -> ScrapeBandcampUseCase:
        return ScrapeBandcampUseCase(
            world,
            world,
            lambda task_id=None: SqlAlchemyBandcampUnitOfWork(session_factory, task_id=task_id),
            stop=StopController(limits, meter=account_case.RunMeter(world)),
        )

    first = await use_case(RunLimits(max_requests=2)).execute_artist(
        BandcampArtistRequest("Artist Name")
    )
    assert first.status is TaskStatus.partial
    assert first.task_id is not None
    spec = await prepare_resume(
        lambda _=None: SqlAlchemyUnitOfWork(session_factory),
        first.task_id,
        False,
        ScrapeRequest(reference=""),
    )
    assert isinstance(spec, BandcampResumeSpec)
    assert isinstance(spec.request, BandcampArtistRequest)

    second = await use_case(NO_LIMITS).execute_artist(spec.request, existing_task=spec.task)

    assert second.status is TaskStatus.succeeded
    assert world.count("search:Artist Name:account") == 1
    assert world.count("search:Artist Name:album") == 1
    assert await release_keys(session_factory) == [
        ("album", 5, "Own album", LABEL_ID),
        ("album", 20, "External album", BAND_ID),
        ("track", 30, "External track", BAND_ID),
    ]


@pytest.mark.parametrize("budget", [1, 2, 3, 4])
async def test_rerunning_the_same_artist_command_gets_through_a_small_budget(
    run_artist: Callable[..., object],
    session_factory: async_sessionmaker[AsyncSession],
    budget: int,
) -> None:
    world = artist_world()

    report: BandcampReport = await run_artist(  # type: ignore[misc]
        world, limits=RunLimits(max_requests=budget)
    )
    runs = 1
    while report.status is TaskStatus.partial:
        assert report.stop_reason is StopReason.budget
        report = await run_artist(world, limits=RunLimits(max_requests=budget))  # type: ignore[misc]
        runs += 1
        assert runs < 10

    assert report.status is TaskStatus.succeeded
    assert report.stop_reason is None
    assert [row[:2] for row in await release_keys(session_factory)] == [
        ("album", 5),
        ("album", 20),
        ("track", 30),
    ]
    assert world.count("release:") == 3


async def test_a_budget_used_up_by_the_last_piece_of_work_is_not_a_stop(
    run_artist: Callable[..., object],
) -> None:
    world = artist_world()

    report: BandcampReport = await run_artist(  # type: ignore[misc]
        world, limits=RunLimits(max_requests=8)
    )

    assert world.request_count == 8
    assert report.status is TaskStatus.succeeded
    assert report.stop_reason is None


async def test_stored_releases_left_after_the_budget_do_not_cut_a_run_short(
    run_artist: Callable[..., object], session_factory: async_sessionmaker[AsyncSession]
) -> None:
    world = artist_world()
    hits = world.search_hits["Artist Name"]
    world.search_hits["Artist Name"] = [hit for hit in hits if hit.id != 20]
    await run_artist(world)  # type: ignore[misc]
    world.search_hits["Artist Name"] = hits

    report: BandcampReport = await run_artist(  # type: ignore[misc]
        world, limits=RunLimits(max_units=1)
    )

    assert report.status is TaskStatus.succeeded
    assert report.attempt_counters["releases_skipped"] == 1
    assert await task_links(session_factory, report) == [("album", 20), ("track", 30)]


def match_world() -> FakeBandcamp:
    world = artist_world()
    world.releases[(ALBUM, 41)] = full(
        ALBUM, 41, account_id=BAND_ID, url=release_url(ALBUM, 41, OTHER_URL), title="Collab"
    )
    world.releases[(ALBUM, 42)] = full(
        ALBUM,
        42,
        account_id=BAND_ID,
        url=release_url(ALBUM, 42, OTHER_URL),
        title="Song for Artist Name",
    )
    world.search_hits["Artist Name"].extend(
        [
            BandcampSearchHit(
                BandcampEntityType.album,
                41,
                "Collab",
                release_url(ALBUM, 41, OTHER_URL),
                account_name="Other Artist & Artist Name",
            ),
            BandcampSearchHit(
                BandcampEntityType.album,
                42,
                "Song for Artist Name",
                release_url(ALBUM, 42, OTHER_URL),
                account_name="Other Artist",
            ),
        ]
    )
    return world


async def test_default_artist_search_includes_collaborations_but_not_features(
    run_artist: Callable[..., object], session_factory: async_sessionmaker[AsyncSession]
) -> None:
    report: BandcampReport = await run_artist(match_world())  # type: ignore[misc]

    assert report.status is TaskStatus.succeeded
    assert [row[:2] for row in await release_keys(session_factory)] == [
        ("album", 5),
        ("album", 20),
        ("album", 41),
        ("track", 30),
    ]
    assert "feature_releases" not in report.counters


async def test_strict_artist_search_keeps_only_main_artist_releases(
    run_artist: Callable[..., object], session_factory: async_sessionmaker[AsyncSession]
) -> None:
    report: BandcampReport = await run_artist(match_world(), strict=True)  # type: ignore[misc]

    assert report.status is TaskStatus.succeeded
    assert [row[:2] for row in await release_keys(session_factory)] == [
        ("album", 5),
        ("album", 20),
        ("track", 30),
    ]


async def test_with_features_includes_and_marks_title_only_features(
    run_artist: Callable[..., object], session_factory: async_sessionmaker[AsyncSession]
) -> None:
    report: BandcampReport = await run_artist(match_world(), with_features=True)  # type: ignore[misc]

    assert report.status is TaskStatus.succeeded
    assert report.counters["feature_releases"] == 1
    async with session_factory() as session:
        feature = await session.get(BandcampReleaseRow, ("album", 42))
        collab = await session.get(BandcampReleaseRow, ("album", 41))
        main = await session.get(BandcampReleaseRow, ("album", 20))
    assert feature is not None
    assert collab is not None
    assert main is not None
    assert feature.is_feature is True
    assert collab.is_feature is False
    assert main.is_feature is False


async def test_strict_and_with_features_are_mutually_exclusive(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    world = match_world()
    use_case = ScrapeBandcampUseCase(
        world,
        world,
        lambda task_id=None: SqlAlchemyBandcampUnitOfWork(session_factory, task_id=task_id),
        stop=StopController(NO_LIMITS, meter=account_case.RunMeter(world)),
    )

    with pytest.raises(BandcampError, match="mutually exclusive"):
        await use_case.execute_artist(
            BandcampArtistRequest("Artist Name", strict=True, with_features=True)
        )
    assert await release_keys(session_factory) == []


async def task_links(
    session_factory: async_sessionmaker[AsyncSession], report: BandcampReport
) -> list[tuple[str, int]]:
    async with session_factory() as session:
        rows = await session.scalars(
            select(BandcampTaskEntityRow).where(
                BandcampTaskEntityRow.task_id == report.task_id,
                BandcampTaskEntityRow.role == TaskEntityRole.member,
            )
        )
        return sorted((row.entity_type, row.entity_id) for row in rows)


async def test_a_failing_external_release_is_stepped_over(
    run_artist: Callable[..., object], session_factory: async_sessionmaker[AsyncSession]
) -> None:
    world = artist_world()
    world.failures["release:album:20"] = BandcampParseError("garbled")

    report: BandcampReport = await run_artist(world)  # type: ignore[misc]

    assert report.status is TaskStatus.partial
    assert report.attempt_counters["releases_failed"] == 1
    assert [row[:2] for row in await release_keys(session_factory)] == [
        ("album", 5),
        ("track", 30),
    ]

    del world.failures["release:album:20"]
    report = await run_artist(world)  # type: ignore[misc]

    assert report.status is TaskStatus.succeeded
    assert world.count("release:album:20") == 2


async def test_skipped_external_releases_are_linked_and_counted(
    run_artist: Callable[..., object], session_factory: async_sessionmaker[AsyncSession]
) -> None:
    world = artist_world()
    await run_artist(world)  # type: ignore[misc]

    report: BandcampReport = await run_artist(world)  # type: ignore[misc]

    assert report.attempt_counters["releases_skipped"] == 2
    assert await task_links(session_factory, report) == [("album", 20), ("track", 30)]


async def store_seller(session_factory: async_sessionmaker[AsyncSession]) -> None:
    async with SqlAlchemyBandcampUnitOfWork(session_factory) as uow:
        await uow.bandcamp.upsert_accounts(
            [BandcampAccount(id=BAND_ID, host="other.example.com", name="Other")]
        )
        await uow.commit()


async def test_a_gone_external_release_of_an_unknown_seller_is_only_counted(
    run_artist: Callable[..., object], session_factory: async_sessionmaker[AsyncSession]
) -> None:
    world = artist_world()
    world.missing.add((ALBUM, 20))
    del world.releases[(TRACK, 30)]
    world.missing.add((TRACK, 30))

    report: BandcampReport = await run_artist(world)  # type: ignore[misc]

    assert report.status is TaskStatus.succeeded
    assert report.counters["releases_gone"] == 2
    assert [row[:2] for row in await release_keys(session_factory)] == [("album", 5)]
    assert await task_links(session_factory, report) == [("album", 5)]


@pytest.mark.parametrize("named_by_hit", [False, True])
async def test_a_gone_external_release_is_recorded_for_its_seller(
    run_artist: Callable[..., object],
    session_factory: async_sessionmaker[AsyncSession],
    named_by_hit: bool,
) -> None:
    world = artist_world()
    world.missing.add((ALBUM, 20))
    hits = world.search_hits["Artist Name"]
    if named_by_hit:
        world.search_hits["Artist Name"] = [
            replace(hit, account_id=BAND_ID) if hit.id == 20 else hit for hit in hits
        ]
    else:
        await store_seller(session_factory)

    await run_artist(world)  # type: ignore[misc]

    assert ("album", 20, "External album", BAND_ID) in await release_keys(session_factory)


async def test_a_gone_external_release_is_not_asked_again_without_force(
    run_artist: Callable[..., object], session_factory: async_sessionmaker[AsyncSession]
) -> None:
    world = artist_world()
    world.missing.add((ALBUM, 20))
    await store_seller(session_factory)
    await run_artist(world)  # type: ignore[misc]

    report: BandcampReport = await run_artist(world)  # type: ignore[misc]

    assert world.count("release:album:20") == 1
    assert report.attempt_counters["releases_skipped"] == 2
    assert "releases_gone" not in report.counters
    assert ("album", 20) in await task_links(session_factory, report)

    await run_artist(world, force=True)  # type: ignore[misc]

    assert world.count("release:album:20") == 2


async def test_force_on_external_releases_survives_resume(
    run_artist: Callable[..., object], session_factory: async_sessionmaker[AsyncSession]
) -> None:
    world = artist_world()
    await run_artist(world)  # type: ignore[misc]
    forced: BandcampReport = await run_artist(  # type: ignore[misc]
        world, force=True, limits=RunLimits(max_units=2)
    )
    assert forced.status is TaskStatus.partial
    assert forced.task_id is not None
    spec = await prepare_resume(
        lambda _=None: SqlAlchemyUnitOfWork(session_factory),
        forced.task_id,
        False,
        ScrapeRequest(reference=""),
    )
    assert isinstance(spec, BandcampResumeSpec)
    assert isinstance(spec.request, BandcampArtistRequest)
    use_case = ScrapeBandcampUseCase(
        world,
        world,
        lambda task_id=None: SqlAlchemyBandcampUnitOfWork(session_factory, task_id=task_id),
        stop=StopController(NO_LIMITS, meter=account_case.RunMeter(world)),
    )

    report = await use_case.execute_artist(spec.request, existing_task=spec.task)

    assert report.status is TaskStatus.succeeded
    assert world.count("release:album:20") == 2  # refetched before the stop, not again
    assert world.count("release:track:30") == 2


async def test_a_search_without_a_matching_name_collects_nobody(
    run_artist: Callable[..., object], session_factory: async_sessionmaker[AsyncSession]
) -> None:
    world = artist_world()

    report: BandcampReport = await run_artist(  # type: ignore[misc]
        replace_hits(world, "Stranger"), "Stranger"
    )

    assert report.status is TaskStatus.failed
    assert "bandcamp search artist" in (report.error or "")
    assert "--account-url" in (report.error or "")
    assert await release_keys(session_factory) == []


def replace_hits(world: FakeBandcamp, query: str) -> FakeBandcamp:
    """Answer *query* with the hits stored for another name, as a fuzzy search would."""
    world.search_hits[query] = world.search_hits["Artist Name"]
    return world


@pytest.mark.parametrize("request_type", [BandcampArtistRequest, BandcampLabelRequest])
async def test_an_unusable_account_url_is_refused_before_a_task_exists(
    session_factory: async_sessionmaker[AsyncSession],
    request_type: type[BandcampArtistRequest | BandcampLabelRequest],
) -> None:
    world = artist_world()
    request = request_type("Artist Name", account_url="not a url")

    report = await execute(use_case(session_factory, world), request)

    assert report.status is TaskStatus.failed
    assert report.task_id is None
    assert world.calls == []
    async with session_factory() as session:
        assert (await session.scalars(select(TaskRow))).all() == []


def use_case(
    session_factory: async_sessionmaker[AsyncSession],
    world: FakeBandcamp,
    limits: RunLimits = NO_LIMITS,
) -> ScrapeBandcampUseCase:
    return ScrapeBandcampUseCase(
        world,
        world,
        lambda task_id=None: SqlAlchemyBandcampUnitOfWork(session_factory, task_id=task_id),
        stop=StopController(limits, meter=account_case.RunMeter(world)),
    )


async def execute(
    case: ScrapeBandcampUseCase, request: BandcampArtistRequest | BandcampLabelRequest
) -> BandcampReport:
    if isinstance(request, BandcampArtistRequest):
        return await case.execute_artist(request)
    return await case.execute_label(request)


async def test_with_features_marks_a_release_already_stored_by_an_account_walk(
    run_artist: Callable[..., object], session_factory: async_sessionmaker[AsyncSession]
) -> None:
    release = match_world().releases[(ALBUM, 42)]
    assert release is not None
    seller = FakeBandcamp(
        account=BandcampAccount(id=BAND_ID, host="other.example.com", name="Other"),
        pages=[
            BandcampListingPage(
                releases=(replace(listed(ALBUM, 42), url=release.url),),
                has_more=False,
                total_pages=1,
            )
        ],
        releases={(ALBUM, 42): release},
    )
    await use_case(session_factory, seller).execute_account(BandcampAccountRequest(OTHER_URL))
    world = match_world()

    report: BandcampReport = await run_artist(world, with_features=True)  # type: ignore[misc]

    assert report.status is TaskStatus.succeeded
    assert world.count("release:album:42") == 0
    assert report.counters["feature_releases"] == 1
    assert ("album", 42) in await task_links(session_factory, report)
    async with session_factory() as session:
        stored = await session.get(BandcampReleaseRow, ("album", 42))
    assert stored is not None
    assert stored.is_feature is True

    again: BandcampReport = await run_artist(world, with_features=True)  # type: ignore[misc]

    assert "feature_releases" not in again.counters


async def test_an_account_url_is_collected_without_searching_for_the_account(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    world = artist_world()

    report = await use_case(session_factory, world).execute_artist(
        BandcampArtistRequest("Artist Name", account_url=ACCOUNT_URL)
    )

    assert report.status is TaskStatus.succeeded
    assert report.account_id == LABEL_ID
    assert world.count("search:Artist Name:account") == 0
    async with session_factory() as session:
        params = (await session.scalars(select(TaskRow))).one().params
    assert params["resolved_account_url"] == ACCOUNT_URL


async def test_an_account_id_chooses_among_the_hits(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    world = artist_world()
    world.search_hits["Artist Name"].insert(
        0,
        BandcampSearchHit(
            BandcampEntityType.account, 999, "Artist Name", "https://namesake.example.com"
        ),
    )

    report = await use_case(session_factory, world).execute_artist(
        BandcampArtistRequest("Artist Name", account_id=LABEL_ID)
    )

    assert report.status is TaskStatus.succeeded
    assert report.account_id == LABEL_ID
    async with session_factory() as session:
        params = (await session.scalars(select(TaskRow))).one().params
    assert params["resolved_account_url"] == ACCOUNT_URL


async def test_an_account_id_the_search_does_not_return_fails_the_task(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    world = artist_world()

    report = await use_case(session_factory, world).execute_artist(
        BandcampArtistRequest("Artist Name", account_id=999)
    )

    assert report.status is TaskStatus.failed
    assert "no Bandcamp artist named" in (report.error or "")
    assert report.task_id is not None
    assert world.count("account") == 0
    assert await release_keys(session_factory) == []


@pytest.mark.parametrize(
    ("error", "status", "stop_reason"),
    [
        (BandcampBlockedError("refused"), TaskStatus.failed, None),
        (QuotaExhaustedError("wait"), TaskStatus.partial, StopReason.quota),
    ],
)
async def test_being_turned_away_on_an_external_release_ends_the_run(
    run_artist: Callable[..., object],
    error: Exception,
    status: TaskStatus,
    stop_reason: StopReason | None,
) -> None:
    world = artist_world()
    world.failures["release:album:20"] = error

    report: BandcampReport = await run_artist(world)  # type: ignore[misc]

    assert (report.status, report.stop_reason) == (status, stop_reason)
    assert report.error == str(error)
    assert "releases_failed" not in report.counters
    assert world.count("release:track:30") == 0


async def test_five_failed_external_releases_in_a_row_end_the_run(
    run_artist: Callable[..., object],
) -> None:
    world = artist_world()
    ids = range(51, 57)
    world.search_hits["Artist Name"].extend(
        BandcampSearchHit(
            BandcampEntityType.album,
            number,
            f"Broken {number}",
            release_url(ALBUM, number, OTHER_URL),
            account_name="Artist Name",
        )
        for number in ids
    )
    for number in ids:
        world.failures[f"release:album:{number}"] = BandcampParseError("garbled")

    report: BandcampReport = await run_artist(world)  # type: ignore[misc]

    assert report.status is TaskStatus.failed
    assert report.error == "garbled"
    assert report.attempt_counters["releases_failed"] == 5
    assert world.count("release:album:55") == 1
    assert world.count("release:album:56") == 0
