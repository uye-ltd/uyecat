"""Deepening: who is owed a full catalogue scrape, and how a slice of it behaves."""

from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from tests.app.fakes import (
    FakeCatalogRepository,
    FakeUnitOfWork,
)
from uyecat.app.estimates import (
    DEFAULT_READ_RATES,
    ReadRates,
)
from uyecat.app.scrape_artist import (
    ScrapeArtistUseCase,
)
from uyecat.app.stop import (
    MAX_CONSECUTIVE_FAILURES,
    RunLimits,
    StopController,
    StopReason,
)
from uyecat.domain.errors import (
    ArtistNotFoundError,
    CatalogUnavailableError,
    DatabaseUnavailableError,
    NotAuthorizedError,
)
from uyecat.domain.models import (
    DEFAULT_CATALOG_PROFILE,
    AlbumGroup,
    ArtistCredit,
    DeepScope,
    EntityLink,
    EntityType,
    ExternalIds,
    PlaylistFilter,
    ScrapeTask,
    TaskEntityRole,
    TaskKind,
    TaskStatus,
)
from uyecat.domain.ports import (
    UnitOfWork,
    UnitOfWorkFactory,
)
from uyecat.infra.spotify.refs import (
    parse_artist_ref,
)
from uyecat_tests.factories import (
    ALBUM_ID,
    ARTIST_ID,
    GUEST_ID,
    QUOTA_RESETS_AT,
    TRACK_ID,
    make_album,
    make_artist,
    make_link,
    make_playlist,
    make_playlist_track,
    make_quota_error,
    make_track,
    sid,
)
from uyecat_tests.fakes import (
    FakeGateway,
)
from uyemanager.app.deepen import (
    ALL_SOURCES,
    DeepenRequest,
    DeepenSource,
    DeepenUseCase,
    kinds_for,
)

NOW = datetime(2026, 9, 20, tzinfo=UTC)


@pytest.fixture
def repository() -> FakeCatalogRepository:
    return FakeCatalogRepository()


@pytest.fixture
def uow_factory(repository: FakeCatalogRepository) -> UnitOfWorkFactory:
    def factory(task_id: UUID | None = None) -> UnitOfWork:
        return FakeUnitOfWork(repository, task_id=task_id)

    return factory


@pytest.fixture
def gateway() -> FakeGateway:
    return FakeGateway(
        artist=make_artist(),
        links=[make_link()],
        albums={ALBUM_ID: make_album()},
        album_tracks={ALBUM_ID: [make_track(external_ids=ExternalIds())]},
        full_tracks={TRACK_ID: make_track()},
    )


@pytest.fixture
def make_use_case(
    gateway: FakeGateway, uow_factory: UnitOfWorkFactory
) -> Callable[..., DeepenUseCase]:
    def build(
        stop: StopController | None = None, *, rates: ReadRates = DEFAULT_READ_RATES
    ) -> DeepenUseCase:
        # One controller for both, as the command wires them.
        stop = stop or StopController()
        return DeepenUseCase(
            ScrapeArtistUseCase(gateway, uow_factory, parse_reference=parse_artist_ref, stop=stop),
            uow_factory,
            stop=stop,
            clock=lambda: NOW,
            rates=rates,
        )

    return build


async def seen_by(
    repository: FakeCatalogRepository,
    kind: TaskKind,
    value: str,
    *,
    role: TaskEntityRole = TaskEntityRole.member,
    primary: bool = True,
) -> None:
    """Record that a task of *kind* saw this artist, the way a sweep would have."""
    task = ScrapeTask(
        id=UUID(int=len(repository.tasks) + 1),
        kind=kind,
        status=TaskStatus.succeeded,
        started_at=NOW,
    )
    await repository.save_task(task)
    await repository.link_entities(
        task.id, EntityType.artist, [EntityLink(source_id=sid(value), role=role)]
    )
    repository.refs[value] = ArtistCredit(source_id=sid(value), name=value)
    if primary:
        repository.primary_artists.add(value)


# --- selection --------------------------------------------------------------


async def test_an_artist_a_task_saw_is_owed(
    repository: FakeCatalogRepository, make_use_case: Callable[..., DeepenUseCase]
) -> None:
    await seen_by(repository, TaskKind.saved_albums, ARTIST_ID)

    report = await make_use_case().execute(DeepenRequest(sources=(TaskKind.saved_albums,)))

    assert report.candidates == 1
    assert report.counters["artists"] == 1


async def test_another_source_is_not_touched(
    repository: FakeCatalogRepository, make_use_case: Callable[..., DeepenUseCase]
) -> None:
    await seen_by(repository, TaskKind.saved_albums, ARTIST_ID)

    report = await make_use_case().execute(DeepenRequest(sources=(TaskKind.my_playlists,)))

    assert report.candidates == 0


async def test_primary_leaves_a_mere_credit_alone(
    repository: FakeCatalogRepository, make_use_case: Callable[..., DeepenUseCase]
) -> None:
    await seen_by(
        repository, TaskKind.saved_albums, GUEST_ID, role=TaskEntityRole.discovered, primary=False
    )

    report = await make_use_case().execute(
        DeepenRequest(sources=(TaskKind.saved_albums,), scope=DeepScope.primary)
    )

    assert report.candidates == 0


async def test_all_takes_every_credit(
    repository: FakeCatalogRepository, make_use_case: Callable[..., DeepenUseCase]
) -> None:
    await seen_by(
        repository, TaskKind.saved_albums, GUEST_ID, role=TaskEntityRole.discovered, primary=False
    )

    report = await make_use_case().execute(
        DeepenRequest(sources=(TaskKind.saved_albums,), scope=DeepScope.all)
    )

    assert report.candidates == 1


async def test_an_enumerated_artist_counts_in_either_scope(
    repository: FakeCatalogRepository, make_use_case: Callable[..., DeepenUseCase]
) -> None:
    """A followed artist is the collection itself, not a credit on one."""
    await seen_by(
        repository, TaskKind.followed_artists, ARTIST_ID, role=TaskEntityRole.member, primary=False
    )

    report = await make_use_case().execute(
        DeepenRequest(sources=(TaskKind.followed_artists,), scope=DeepScope.primary)
    )

    assert report.candidates == 1


# --- staleness --------------------------------------------------------------


async def test_a_recently_fetched_artist_is_skipped(
    repository: FakeCatalogRepository, make_use_case: Callable[..., DeepenUseCase]
) -> None:
    await seen_by(repository, TaskKind.saved_albums, ARTIST_ID)
    repository.completions[(ARTIST_ID, DEFAULT_CATALOG_PROFILE.key)] = NOW - timedelta(days=1)

    report = await make_use_case().execute(DeepenRequest(sources=(TaskKind.saved_albums,)))

    assert report.candidates == 0


async def test_a_long_stale_artist_is_redone(
    repository: FakeCatalogRepository, make_use_case: Callable[..., DeepenUseCase]
) -> None:
    await seen_by(repository, TaskKind.saved_albums, ARTIST_ID)
    repository.completions[(ARTIST_ID, DEFAULT_CATALOG_PROFILE.key)] = NOW - timedelta(days=90)

    report = await make_use_case().execute(DeepenRequest(sources=(TaskKind.saved_albums,)))

    assert report.candidates == 1


async def test_zero_staleness_refreshes_everyone(
    repository: FakeCatalogRepository, make_use_case: Callable[..., DeepenUseCase]
) -> None:
    await seen_by(repository, TaskKind.saved_albums, ARTIST_ID)
    repository.completions[(ARTIST_ID, DEFAULT_CATALOG_PROFILE.key)] = NOW - timedelta(seconds=1)

    report = await make_use_case().execute(
        DeepenRequest(sources=(TaskKind.saved_albums,), stale_after=timedelta(0))
    )

    assert report.candidates == 1


# --- running ----------------------------------------------------------------


async def test_each_artist_becomes_a_child_task(
    repository: FakeCatalogRepository, make_use_case: Callable[..., DeepenUseCase]
) -> None:
    await seen_by(repository, TaskKind.saved_albums, ARTIST_ID)

    report = await make_use_case().execute(DeepenRequest(sources=(TaskKind.saved_albums,)))

    child = next(task for task in repository.tasks if task.id == report.child_task_ids[0])
    assert child.kind is TaskKind.artist_catalog
    assert child.parent_id == report.task_id


async def test_a_budget_stops_between_artists(
    repository: FakeCatalogRepository, make_use_case: Callable[..., DeepenUseCase]
) -> None:
    await seen_by(repository, TaskKind.saved_albums, ARTIST_ID)
    await seen_by(repository, TaskKind.saved_albums, GUEST_ID)
    stop = StopController(RunLimits(max_units=1))

    report = await make_use_case(stop).execute(DeepenRequest(sources=(TaskKind.saved_albums,)))

    assert report.candidates == 2
    assert report.counters["artists"] == 1
    assert report.status is TaskStatus.partial
    assert report.stop_reason is StopReason.budget


async def test_an_exhausted_quota_is_partial_not_failed(
    repository: FakeCatalogRepository,
    gateway: FakeGateway,
    make_use_case: Callable[..., DeepenUseCase],
) -> None:
    await seen_by(repository, TaskKind.saved_albums, ARTIST_ID)
    gateway.artist_failure = make_quota_error()

    report = await make_use_case().execute(DeepenRequest(sources=(TaskKind.saved_albums,)))

    assert report.status is TaskStatus.partial
    assert report.stop_reason is StopReason.quota
    assert repository.tasks[-1].status is TaskStatus.partial


async def test_a_quota_stops_the_walk_instead_of_grinding_through_the_rest(
    repository: FakeCatalogRepository,
    gateway: FakeGateway,
    make_use_case: Callable[..., DeepenUseCase],
) -> None:
    """The whole point: 10k candidates against a spent quota is hours of nothing."""
    for value in (ARTIST_ID, GUEST_ID, "third-artist"):
        await seen_by(repository, TaskKind.saved_albums, value)
    gateway.artist_failure = make_quota_error()

    report = await make_use_case().execute(DeepenRequest(sources=(TaskKind.saved_albums,)))

    assert report.candidates == 3
    assert report.counters.get("artists", 0) == 0
    assert gateway.artist_calls == 1


async def test_the_refusal_is_remembered(
    repository: FakeCatalogRepository,
    gateway: FakeGateway,
    make_use_case: Callable[..., DeepenUseCase],
) -> None:
    await seen_by(repository, TaskKind.saved_albums, ARTIST_ID)
    gateway.artist_failure = make_quota_error("/artists/abc")

    await make_use_case().execute(DeepenRequest(sources=(TaskKind.saved_albums,)))

    assert repository.limits["artists"].resets_at == QUOTA_RESETS_AT


async def test_a_deleted_artist_does_not_block_the_ones_behind_it(
    repository: FakeCatalogRepository,
    gateway: FakeGateway,
    make_use_case: Callable[..., DeepenUseCase],
) -> None:
    await seen_by(repository, TaskKind.saved_albums, GUEST_ID)
    await seen_by(repository, TaskKind.saved_albums, ARTIST_ID)
    gateway.artist_failures = {GUEST_ID: ArtistNotFoundError("gone")}
    request = DeepenRequest(sources=(TaskKind.saved_albums,))

    first = await make_use_case().execute(request)
    second = await make_use_case().execute(request)

    assert first.status is TaskStatus.succeeded
    assert first.attempt_counters == {"artists_missing": 1, "artists": 1, "succeeded": 1}
    assert second.candidates == 0


async def test_one_failing_artist_is_counted_and_passed(
    repository: FakeCatalogRepository,
    gateway: FakeGateway,
    make_use_case: Callable[..., DeepenUseCase],
) -> None:
    await seen_by(repository, TaskKind.saved_albums, GUEST_ID)
    await seen_by(repository, TaskKind.saved_albums, ARTIST_ID)
    gateway.artist_failures = {GUEST_ID: CatalogUnavailableError("503")}
    request = DeepenRequest(sources=(TaskKind.saved_albums,))

    first = await make_use_case().execute(request)
    second = await make_use_case().execute(request)

    assert first.status is TaskStatus.partial
    assert first.attempt_counters == {"artists": 2, "failed": 1, "succeeded": 1}
    assert second.candidates == 1  # still owed


async def test_an_artist_that_cannot_be_fetched_does_not_use_up_the_artist_budget(
    repository: FakeCatalogRepository,
    gateway: FakeGateway,
    make_use_case: Callable[..., DeepenUseCase],
) -> None:
    """It stays owed, and otherwise every run with a budget of one would stop at it again."""
    await seen_by(repository, TaskKind.saved_albums, GUEST_ID)
    await seen_by(repository, TaskKind.saved_albums, ARTIST_ID)
    gateway.artist_failures = {GUEST_ID: CatalogUnavailableError("503")}
    stop = StopController(RunLimits(max_units=1))

    report = await make_use_case(stop).execute(DeepenRequest(sources=(TaskKind.saved_albums,)))

    assert report.attempt_counters == {"artists": 2, "failed": 1, "succeeded": 1}


async def test_an_artist_stuck_on_one_album_uses_the_artist_budget_only_once(
    repository: FakeCatalogRepository,
    gateway: FakeGateway,
    make_use_case: Callable[..., DeepenUseCase],
) -> None:
    await seen_by(repository, TaskKind.saved_albums, GUEST_ID)
    await seen_by(repository, TaskKind.saved_albums, ARTIST_ID)
    broken = sid("broken-album")
    gateway.links = [
        make_link(artist_source_id=sid(GUEST_ID)),
        make_link(artist_source_id=sid(GUEST_ID), album_source_id=broken),
        make_link(),
    ]
    gateway.album_failures = {broken.value: CatalogUnavailableError("503")}
    request = DeepenRequest(sources=(TaskKind.saved_albums,))

    first = await make_use_case(StopController(RunLimits(max_units=1))).execute(request)
    second = await make_use_case(StopController(RunLimits(max_units=1))).execute(request)

    # The first run stored the album that can be read; the second had nothing left to store.
    assert first.attempt_counters == {"artists": 1, "partial": 1}
    assert second.attempt_counters == {"artists": 2, "partial": 1, "succeeded": 1}


async def test_failures_in_a_row_end_the_run(
    repository: FakeCatalogRepository,
    gateway: FakeGateway,
    make_use_case: Callable[..., DeepenUseCase],
) -> None:
    for index in range(MAX_CONSECUTIVE_FAILURES + 2):
        await seen_by(repository, TaskKind.saved_albums, f"{index:022d}")
    gateway.artist_failure = DatabaseUnavailableError("network is down")

    report = await make_use_case().execute(DeepenRequest(sources=(TaskKind.saved_albums,)))

    assert report.status is TaskStatus.failed
    assert report.transient
    assert report.error is not None
    assert "network is down" in report.error
    assert gateway.artist_calls == MAX_CONSECUTIVE_FAILURES


async def test_unreadable_albums_in_a_row_count_across_artists(
    repository: FakeCatalogRepository,
    gateway: FakeGateway,
    make_use_case: Callable[..., DeepenUseCase],
) -> None:
    """Otherwise artists with few albums would each end `partial` and hide a general fault."""
    artists = [f"{index:022d}" for index in range(3 * MAX_CONSECUTIVE_FAILURES)]
    for artist in artists:
        await seen_by(repository, TaskKind.saved_albums, artist)
    gateway.links = [make_link(artist_source_id=sid(artist)) for artist in artists]
    gateway.album_failure = CatalogUnavailableError("albums are down")

    report = await make_use_case().execute(DeepenRequest(sources=(TaskKind.saved_albums,)))

    assert report.status is TaskStatus.failed
    assert "albums are down" in (report.error or "")
    assert report.attempt_counters == {
        "artists": 2 * MAX_CONSECUTIVE_FAILURES - 1,
        "partial": MAX_CONSECUTIVE_FAILURES - 1,
        "failed": MAX_CONSECUTIVE_FAILURES,
    }


async def test_a_run_without_one_good_artist_says_why(
    repository: FakeCatalogRepository,
    gateway: FakeGateway,
    make_use_case: Callable[..., DeepenUseCase],
) -> None:
    await seen_by(repository, TaskKind.saved_albums, ARTIST_ID)
    gateway.artist_failure = DatabaseUnavailableError("away")

    report = await make_use_case().execute(DeepenRequest(sources=(TaskKind.saved_albums,)))

    assert (report.status, report.error, report.transient) == (TaskStatus.failed, "away", True)


async def test_refused_credentials_end_the_run_at_once(
    repository: FakeCatalogRepository,
    gateway: FakeGateway,
    make_use_case: Callable[..., DeepenUseCase],
) -> None:
    """That is not about the artist: the next one would be refused too."""
    await seen_by(repository, TaskKind.saved_albums, ARTIST_ID)
    await seen_by(repository, TaskKind.saved_albums, GUEST_ID)
    gateway.artist_failure = NotAuthorizedError("not logged in")

    report = await make_use_case().execute(DeepenRequest(sources=(TaskKind.saved_albums,)))

    assert (report.status, report.error) == (TaskStatus.failed, "not logged in")
    assert not report.transient
    assert report.attempt_counters == {}
    assert gateway.artist_calls == 1


async def test_an_artist_with_a_withdrawn_release_is_not_owed_again(
    repository: FakeCatalogRepository,
    gateway: FakeGateway,
    make_use_case: Callable[..., DeepenUseCase],
) -> None:
    await seen_by(repository, TaskKind.saved_albums, ARTIST_ID)
    gateway.albums = {}
    request = DeepenRequest(sources=(TaskKind.saved_albums,))

    first = await make_use_case().execute(request)
    second = await make_use_case().execute(request)

    assert first.attempt_counters == {"artists": 1, "partial": 1}
    assert second.candidates == 0


async def test_a_release_two_artists_share_is_fetched_once(
    repository: FakeCatalogRepository,
    gateway: FakeGateway,
    make_use_case: Callable[..., DeepenUseCase],
) -> None:
    await seen_by(repository, TaskKind.saved_albums, ARTIST_ID)
    await seen_by(repository, TaskKind.saved_albums, GUEST_ID)
    gateway.links.append(make_link(artist_source_id=sid(GUEST_ID)))

    report = await make_use_case().execute(DeepenRequest(sources=(TaskKind.saved_albums,)))

    assert report.attempt_counters == {"artists": 2, "succeeded": 2}
    assert gateway.album_batches == [[ALBUM_ID]]
    assert set(repository.links) == {(ARTIST_ID, ALBUM_ID), (GUEST_ID, ALBUM_ID)}


async def test_a_budget_smaller_than_one_artist_still_gets_through_it(
    repository: FakeCatalogRepository,
    gateway: FakeGateway,
    make_use_case: Callable[..., DeepenUseCase],
) -> None:
    await seen_by(repository, TaskKind.saved_albums, ARTIST_ID)
    ids = [f"album-{index}" for index in range(45)]
    gateway.links = [make_link(album_source_id=sid(value)) for value in ids]
    gateway.albums = {value: make_album(source_id=sid(value)) for value in ids}

    class Meter:
        @property
        def request_count(self) -> int:
            return gateway.artist_calls - before

    owed = 1
    runs = 0
    while owed:
        before = gateway.artist_calls
        stop = StopController(RunLimits(max_requests=1), meter=Meter())
        await make_use_case(stop).execute(DeepenRequest(sources=(TaskKind.saved_albums,)))
        dry = await make_use_case().execute(
            DeepenRequest(sources=(TaskKind.saved_albums,), dry_run=True)
        )
        owed = dry.candidates
        runs += 1
        assert runs < 5

    assert runs == 3
    assert [len(batch) for batch in gateway.album_batches] == [20, 20, 5]


async def test_a_dry_run_writes_nothing(
    repository: FakeCatalogRepository, make_use_case: Callable[..., DeepenUseCase]
) -> None:
    await seen_by(repository, TaskKind.saved_albums, ARTIST_ID)
    before = len(repository.tasks)

    report = await make_use_case().execute(
        DeepenRequest(sources=(TaskKind.saved_albums,), dry_run=True)
    )

    assert report.candidates == 1
    assert report.dry_run
    assert len(repository.tasks) == before


async def test_no_sources_means_no_work(make_use_case: Callable[..., DeepenUseCase]) -> None:
    report = await make_use_case().execute(DeepenRequest(sources=()))

    assert report.candidates == 0


# --- source names -----------------------------------------------------------


def test_all_expands_to_every_kind() -> None:
    assert kinds_for([DeepenSource.all]) == ALL_SOURCES


def test_sources_are_merged_without_duplicates() -> None:
    merged = kinds_for([DeepenSource.followed, DeepenSource.followed, DeepenSource.playlists])

    assert merged == (TaskKind.followed_artists, TaskKind.my_playlists, TaskKind.playlist)


def test_every_source_names_at_least_one_kind() -> None:
    assert all(source.kinds for source in DeepenSource)


# --- what a run costs -------------------------------------------------------


def walked(repository: FakeCatalogRepository, artist: str, group: AlbumGroup, albums: int) -> None:
    for index in range(albums):
        album = f"{group}-{index}"
        repository.links[(artist, album)] = make_link(
            artist_source_id=sid(artist), album_source_id=sid(album), album_group=group
        )


async def test_the_estimate_comes_from_walks_already_done(
    repository: FakeCatalogRepository, make_use_case: Callable[..., DeepenUseCase]
) -> None:
    """Measured, not assumed: the old constant was wrong by two orders of magnitude."""
    await seen_by(repository, TaskKind.saved_albums, ARTIST_ID)
    repository.links[(ARTIST_ID, ALBUM_ID)] = make_link()
    repository.links[(ARTIST_ID, GUEST_ID)] = make_link(album_source_id=sid(GUEST_ID))

    report = await make_use_case().execute(
        DeepenRequest(sources=(TaskKind.saved_albums,), dry_run=True)
    )

    assert report.estimate.albums_per_artist == 2.0
    assert report.estimate.albums == 2


async def test_nothing_walked_yet_means_no_estimate(
    repository: FakeCatalogRepository, make_use_case: Callable[..., DeepenUseCase]
) -> None:
    await seen_by(repository, TaskKind.saved_albums, ARTIST_ID)

    report = await make_use_case().execute(
        DeepenRequest(sources=(TaskKind.saved_albums,), dry_run=True)
    )

    assert report.estimate.albums_per_artist is None
    assert report.estimate.requests is None


async def test_full_tracks_cost_more(
    repository: FakeCatalogRepository, make_use_case: Callable[..., DeepenUseCase]
) -> None:
    await seen_by(repository, TaskKind.saved_albums, ARTIST_ID)
    walked(repository, ARTIST_ID, AlbumGroup.album, 40)

    cheap = await make_use_case().execute(
        DeepenRequest(sources=(TaskKind.saved_albums,), dry_run=True)
    )
    dear = await make_use_case().execute(
        DeepenRequest(sources=(TaskKind.saved_albums,), fetch_full_tracks=True, dry_run=True)
    )

    assert cheap.estimate.requests is not None
    assert dear.estimate.requests is not None
    assert dear.estimate.requests > cheap.estimate.requests


@pytest.mark.parametrize(
    ("full_tracks", "batched", "expected"),
    [
        # The artist, 3 + 1 pages of its listings and 110 albums in batches of 20.
        (False, True, 1 + 4 + 6),
        # The tracks of 20 albums take five requests more.
        (True, True, 1 + 4 + 6 + 27.5),
        (False, False, 1 + 4 + 110),
        # Without batches a request brings back one track, and an album has about twelve.
        (True, False, 1 + 4 + 110 * 13),
    ],
)
async def test_an_artist_costs_its_listings_and_its_albums(
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., DeepenUseCase],
    full_tracks: bool,
    batched: bool,
    expected: float,
) -> None:
    await seen_by(repository, TaskKind.saved_albums, GUEST_ID)
    walked(repository, ARTIST_ID, AlbumGroup.album, 101)
    walked(repository, ARTIST_ID, AlbumGroup.single, 9)
    walked(repository, ARTIST_ID, AlbumGroup.appears_on, 500)
    use_case = make_use_case(rates=ReadRates(album_page_size=50, batched=batched))

    report = await use_case.execute(
        DeepenRequest(sources=(TaskKind.saved_albums,), fetch_full_tracks=full_tracks, dry_run=True)
    )

    # `appears_on` was not asked for, so it is not priced either.
    assert report.estimate.albums_per_artist == 110
    assert report.estimate.requests_per_artist == pytest.approx(expected)


async def test_a_group_that_is_empty_still_costs_its_listing(
    repository: FakeCatalogRepository, make_use_case: Callable[..., DeepenUseCase]
) -> None:
    await seen_by(repository, TaskKind.saved_albums, GUEST_ID)
    walked(repository, ARTIST_ID, AlbumGroup.album, 1)

    report = await make_use_case().execute(
        DeepenRequest(
            sources=(TaskKind.saved_albums,), include_groups=tuple(AlbumGroup), dry_run=True
        )
    )

    assert report.estimate.requests == 1 + 4 + 1


async def test_groups_nobody_was_walked_for_have_no_estimate(
    repository: FakeCatalogRepository, make_use_case: Callable[..., DeepenUseCase]
) -> None:
    await seen_by(repository, TaskKind.saved_albums, GUEST_ID)
    walked(repository, ARTIST_ID, AlbumGroup.album, 1)

    report = await make_use_case().execute(
        DeepenRequest(
            sources=(TaskKind.saved_albums,),
            include_groups=(AlbumGroup.appears_on,),
            dry_run=True,
        )
    )

    assert report.estimate.requests is None


async def test_the_request_carries_the_chosen_groups(
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., DeepenUseCase],
) -> None:
    await seen_by(repository, TaskKind.saved_albums, ARTIST_ID)

    await make_use_case().execute(
        DeepenRequest(sources=(TaskKind.saved_albums,), include_groups=(AlbumGroup.album,))
    )

    assert repository.tasks[-1].kind is TaskKind.deepen


# --- artists of some playlists only -----------------------------------------


async def in_playlist(
    repository: FakeCatalogRepository, value: str, owner: str, *artists: str
) -> None:
    await repository.upsert_playlists([make_playlist(source_id=sid(value), owner_id=owner)])
    credits_ = tuple(ArtistCredit(source_id=sid(artist), name=artist) for artist in artists)
    track = make_track(source_id=sid(f"track-{value}"), artists=credits_)
    await repository.replace_playlist_tracks(sid(value), [make_playlist_track(track)])


@pytest.mark.parametrize(
    ("playlists", "scope", "owed"),
    [
        (None, DeepScope.primary, 4),
        (PlaylistFilter(owner_id="me"), DeepScope.primary, 2),
        (PlaylistFilter(owner_id="me"), DeepScope.all, 3),
        (PlaylistFilter(playlist_id="mine"), DeepScope.primary, 1),
        (PlaylistFilter(owner_id="me", playlist_id="theirs"), DeepScope.all, 0),
    ],
)
async def test_only_artists_of_the_playlists_asked_for_are_owed(
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., DeepenUseCase],
    playlists: PlaylistFilter | None,
    scope: DeepScope,
    owed: int,
) -> None:
    a, b, c, d = (letter * 22 for letter in "abcd")
    for value in (a, b, c, d):
        await seen_by(repository, TaskKind.my_playlists, value)
    await in_playlist(repository, "mine", "me", a, b)
    await in_playlist(repository, "also-mine", "me", c)
    await in_playlist(repository, "theirs", "friend", d)
    request = DeepenRequest(sources=(TaskKind.my_playlists,), scope=scope, playlists=playlists)

    estimate = await make_use_case().execute(replace(request, dry_run=True))
    report = await make_use_case().execute(request)

    assert estimate.candidates == report.candidates == owed
    assert report.counters.get("artists", 0) == owed


# --- looking for new releases only ------------------------------------------


async def test_stored_albums_are_skipped_while_every_artist_is_asked_again(
    repository: FakeCatalogRepository,
    gateway: FakeGateway,
    make_use_case: Callable[..., DeepenUseCase],
) -> None:
    await seen_by(repository, TaskKind.followed_artists, ARTIST_ID)
    request = DeepenRequest(
        sources=(TaskKind.followed_artists,),
        stale_after=timedelta(0),
        albums_fresh_since=datetime(1970, 1, 1, tzinfo=UTC),
    )
    await make_use_case().execute(request)
    for completions in (repository.completions, repository.album_completions):
        completions.update(dict.fromkeys(completions, NOW - timedelta(days=400)))
    gateway.links.append(make_link(album_source_id=sid("new")))
    gateway.albums["new"] = make_album(source_id=sid("new"))

    report = await make_use_case().execute(request)

    assert report.counters["artists"] == 1
    assert gateway.album_batches == [[ALBUM_ID], ["new"]]
