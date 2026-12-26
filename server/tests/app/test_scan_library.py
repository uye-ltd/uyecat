"""Walking a library source: what gets stored, with which role, and what is skipped."""

from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID

import pytest

from tests.app.fakes import (
    FakeCatalogRepository,
    FakeLibraryGateway,
    FakeUnitOfWork,
    RecordingProgress,
)
from uyecat.app.scan_library import (
    LISTED_AT,
    LibrarySource,
    ScanLibraryUseCase,
    ScanRequest,
)
from uyecat.app.stop import (
    MAX_CONSECUTIVE_FAILURES,
    RunLimits,
    StopController,
    StopReason,
)
from uyecat.domain.errors import (
    DatabaseUnavailableError,
    NotAuthorizedError,
    PlaylistUnavailableError,
    ScraperError,
)
from uyecat.domain.models import (
    ArtistCredit,
    EntityType,
    Playlist,
    TaskEntityRole,
    TaskStatus,
)
from uyecat.domain.ports import (
    UnitOfWork,
    UnitOfWorkFactory,
)
from uyecat_tests.factories import (
    ALBUM_ID,
    ARTIST_ID,
    GUEST_ID,
    QUOTA_RESETS_AT,
    TRACK_ID,
    make_album,
    make_artist,
    make_playlist_track,
    make_quota_error,
    make_track,
    sid,
)
from uyecat_tests.fakes import (
    FakeGateway,
)

PLAYLIST_ID = "37i9dQZF1DXcBWIGoYBM5M"
ADDED = datetime(2026, 3, 1, tzinfo=UTC)


@pytest.fixture
def repository() -> FakeCatalogRepository:
    return FakeCatalogRepository()


@pytest.fixture
def uow_factory(repository: FakeCatalogRepository) -> UnitOfWorkFactory:
    def factory(task_id: UUID | None = None) -> UnitOfWork:
        return FakeUnitOfWork(repository, task_id=task_id)

    return factory


@pytest.fixture
def library() -> FakeLibraryGateway:
    return FakeLibraryGateway()


@pytest.fixture
def make_use_case(
    library: FakeLibraryGateway, uow_factory: UnitOfWorkFactory
) -> Callable[..., ScanLibraryUseCase]:
    def build(**kwargs: object) -> ScanLibraryUseCase:
        return ScanLibraryUseCase(library, uow_factory, **kwargs)  # type: ignore[arg-type]

    return build


def role_of(repository: FakeCatalogRepository, entity: EntityType, value: str) -> TaskEntityRole:
    internal = repository.internal_ids[(entity, value)]
    link = next(
        link
        for link in repository.entity_links.values()
        if link.entity_type is entity and link.entity_id == internal
    )
    return link.role


def added_at_of(
    repository: FakeCatalogRepository, entity: EntityType, value: str
) -> datetime | None:
    internal = repository.internal_ids[(entity, value)]
    link = next(
        link
        for link in repository.entity_links.values()
        if link.entity_type is entity and link.entity_id == internal
    )
    return link.added_at


# --- followed artists ------------------------------------------------------


async def test_followed_artists_are_stored_as_members(
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScanLibraryUseCase],
) -> None:
    library.followed = [make_artist()]

    report = await make_use_case().execute(ScanRequest(source=LibrarySource.followed_artists))

    assert report.status is TaskStatus.succeeded
    assert report.counters["artists"] == 1
    assert ARTIST_ID in repository.artists
    assert role_of(repository, EntityType.artist, ARTIST_ID) is TaskEntityRole.member


async def test_a_task_says_when_the_attempt_that_read_the_listing_began(
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScanLibraryUseCase],
) -> None:
    library.followed = [make_artist()]
    request = ScanRequest(source=LibrarySource.followed_artists)
    stopped = StopController()
    stopped.request(StopReason.interrupted)

    cut = await make_use_case(stop=stopped).execute(request)
    task = await repository.get_task(cut.task_id)
    assert task is not None
    assert LISTED_AT not in task.params

    later = datetime(2030, 1, 1, tzinfo=UTC)
    await make_use_case(clock=lambda: later).execute(request, existing_task=task)

    assert repository.tasks[-1].params[LISTED_AT] == later.isoformat()


async def test_the_task_records_its_source(
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScanLibraryUseCase],
) -> None:
    library.followed = [make_artist()]

    await make_use_case().execute(ScanRequest(source=LibrarySource.followed_artists))

    task = repository.tasks[0]
    assert task.kind.value == "followed_artists"
    assert task.params["source"] == "followed_artists"
    assert task.parent_id is None


# --- saved tracks ----------------------------------------------------------


async def test_saved_tracks_are_members_and_their_credits_are_discovered(
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScanLibraryUseCase],
) -> None:
    track = make_track(
        artists=(
            ArtistCredit(source_id=sid(ARTIST_ID), name="Radiohead"),
            ArtistCredit(source_id=sid(GUEST_ID), name="Guest Player"),
        )
    )
    library.saved_tracks = [(track, ADDED)]

    await make_use_case().execute(ScanRequest(source=LibrarySource.saved_tracks))

    assert role_of(repository, EntityType.track, TRACK_ID) is TaskEntityRole.member
    assert role_of(repository, EntityType.artist, GUEST_ID) is TaskEntityRole.discovered


async def test_saved_tracks_keep_when_they_were_liked(
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScanLibraryUseCase],
) -> None:
    library.saved_tracks = [(make_track(), ADDED)]

    await make_use_case().execute(ScanRequest(source=LibrarySource.saved_tracks))

    assert added_at_of(repository, EntityType.track, TRACK_ID) == ADDED


async def test_discovered_entities_have_no_added_at(
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScanLibraryUseCase],
) -> None:
    library.saved_tracks = [(make_track(), ADDED)]

    await make_use_case().execute(ScanRequest(source=LibrarySource.saved_tracks))

    assert added_at_of(repository, EntityType.artist, ARTIST_ID) is None


# --- saved albums ----------------------------------------------------------


async def test_saved_albums_are_members(
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScanLibraryUseCase],
) -> None:
    library.saved_albums = [(make_album(), ADDED)]

    await make_use_case().execute(ScanRequest(source=LibrarySource.saved_albums))

    assert role_of(repository, EntityType.album, ALBUM_ID) is TaskEntityRole.member
    assert added_at_of(repository, EntityType.album, ALBUM_ID) == ADDED


# --- playlists -------------------------------------------------------------


def make_playlist(
    playlist_id: str = PLAYLIST_ID,
    owner: str = "igor",
    snapshot: str | None = "snap-1",
) -> Playlist:
    return Playlist(
        source_id=sid(playlist_id), name="On Repeat", owner_id=owner, snapshot_id=snapshot
    )


async def test_my_playlists_are_members_and_their_tracks_are_discovered(
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScanLibraryUseCase],
) -> None:
    library.playlists = [make_playlist()]
    library.playlist_items = {
        PLAYLIST_ID: [make_playlist_track(make_track(), position=1, added_at=ADDED)]
    }

    await make_use_case().execute(ScanRequest(source=LibrarySource.my_playlists))

    assert role_of(repository, EntityType.playlist, PLAYLIST_ID) is TaskEntityRole.member
    assert role_of(repository, EntityType.track, TRACK_ID) is TaskEntityRole.discovered
    assert len(repository.playlist_tracks[PLAYLIST_ID]) == 1


async def test_owned_only_skips_other_peoples_playlists(
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScanLibraryUseCase],
) -> None:
    library.user_id = "igor"
    library.playlists = [make_playlist(), make_playlist("other-playlist-id", owner="stranger")]
    library.playlist_items = {}

    await make_use_case().execute(ScanRequest(source=LibrarySource.my_playlists, owned_only=True))

    assert list(repository.playlists) == [PLAYLIST_ID]


async def test_one_playlist_is_the_target_and_its_tracks_are_members(
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScanLibraryUseCase],
) -> None:
    library.playlists = [make_playlist()]
    library.playlist_items = {
        PLAYLIST_ID: [make_playlist_track(make_track(), position=1, added_at=ADDED)]
    }

    await make_use_case().execute(ScanRequest(source=LibrarySource.playlist, target=PLAYLIST_ID))

    assert role_of(repository, EntityType.playlist, PLAYLIST_ID) is TaskEntityRole.target
    assert role_of(repository, EntityType.track, TRACK_ID) is TaskEntityRole.member
    assert added_at_of(repository, EntityType.track, TRACK_ID) == ADDED


async def test_a_playlist_scan_without_a_target_fails(
    make_use_case: Callable[..., ScanLibraryUseCase],
    repository: FakeCatalogRepository,
) -> None:
    report = await make_use_case().execute(ScanRequest(source=LibrarySource.playlist))

    assert report.status is TaskStatus.failed
    assert report.error is not None
    assert repository.tasks[0].status is TaskStatus.failed


# --- scopes ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (LibrarySource.followed_artists, ("user-follow-read",)),
        (LibrarySource.saved_tracks, ("user-library-read",)),
        (LibrarySource.saved_albums, ("user-library-read",)),
        (LibrarySource.playlist, ("playlist-read-private",)),
    ],
)
def test_each_source_declares_its_minimum_scopes(
    source: LibrarySource, expected: tuple[str, ...]
) -> None:
    assert source.scopes == expected


def test_every_source_maps_to_its_own_task_kind() -> None:
    kinds = {source.task_kind for source in LibrarySource}

    assert len(kinds) == len(LibrarySource)


async def test_work_is_committed_as_it_goes(
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScanLibraryUseCase],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A long sweep must leave finished batches behind rather than buffer everything."""
    monkeypatch.setattr("uyecat.app.scan_library.BATCH_SIZE", 2)
    library.followed = [make_artist(source_id=sid(f"artist-{i}"), name=f"A{i}") for i in range(5)]
    committed: list[int] = []
    original = FakeUnitOfWork.commit

    async def counting_commit(self: FakeUnitOfWork) -> None:
        await original(self)
        committed.append(len(repository.artists))

    monkeypatch.setattr(FakeUnitOfWork, "commit", counting_commit)

    await make_use_case().execute(ScanRequest(source=LibrarySource.followed_artists))

    # Artists appear progressively, not all at the final commit.
    assert committed[:4] == [0, 2, 4, 5]
    assert len(repository.artists) == 5


async def test_each_playlist_is_its_own_batch(
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScanLibraryUseCase],
) -> None:
    library.playlists = [make_playlist(), make_playlist("second-playlist-id")]
    library.playlist_items = {
        PLAYLIST_ID: [make_playlist_track(make_track(), position=1)],
        "second-playlist-id": [],
    }

    await make_use_case().execute(ScanRequest(source=LibrarySource.my_playlists))

    assert set(repository.playlists) == {PLAYLIST_ID, "second-playlist-id"}
    assert set(repository.playlist_tracks) == {PLAYLIST_ID, "second-playlist-id"}


async def test_a_saved_tracks_album_is_stored_with_its_details(
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScanLibraryUseCase],
) -> None:
    """The gap the blue-track query exposed: the album came with the track all along."""
    album = make_album()
    library.saved_tracks = [(make_track(album=album), ADDED)]

    report = await make_use_case().execute(ScanRequest(source=LibrarySource.saved_tracks))

    assert report.counters["album_details"] == 1
    assert repository.albums[ALBUM_ID].name == "OK Computer"
    assert repository.albums[ALBUM_ID].release_date is not None


async def test_playlist_item_payloads_are_kept(
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScanLibraryUseCase],
) -> None:
    """Without the raw item, a playlist track's album cannot be recovered offline."""
    library.playlists = [make_playlist()]
    library.playlist_items = {PLAYLIST_ID: [make_playlist_track(make_track())]}

    await make_use_case().execute(ScanRequest(source=LibrarySource.my_playlists))

    endpoints = {payload.endpoint for payload in repository.raw}
    assert any(e.endswith("/items") for e in endpoints)


# --- skipping what is already stored ---------------------------------------


async def test_a_finished_playlist_records_the_snapshot_it_came_from(
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScanLibraryUseCase],
) -> None:
    library.playlists = [make_playlist()]
    library.playlist_items = {PLAYLIST_ID: [make_playlist_track(make_track())]}

    await make_use_case().execute(ScanRequest(source=LibrarySource.my_playlists))

    assert repository.item_snapshots == {PLAYLIST_ID: "snap-1"}


async def test_an_unchanged_playlist_is_not_read_again(
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScanLibraryUseCase],
) -> None:
    repository.item_snapshots[PLAYLIST_ID] = "snap-1"
    library.playlists = [make_playlist()]
    library.playlist_items = {PLAYLIST_ID: [make_playlist_track(make_track())]}

    report = await make_use_case().execute(ScanRequest(source=LibrarySource.my_playlists))

    assert library.items_requested == []
    assert report.attempt_counters["playlists_skipped"] == 1
    # The task still saw the playlist, so provenance is recorded either way.
    assert role_of(repository, EntityType.playlist, PLAYLIST_ID) is TaskEntityRole.member


async def test_a_changed_snapshot_is_read_again(
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScanLibraryUseCase],
) -> None:
    repository.item_snapshots[PLAYLIST_ID] = "snap-0"
    library.playlists = [make_playlist(snapshot="snap-1")]
    library.playlist_items = {PLAYLIST_ID: [make_playlist_track(make_track())]}

    report = await make_use_case().execute(ScanRequest(source=LibrarySource.my_playlists))

    assert library.items_requested == [PLAYLIST_ID]
    assert report.attempt_counters["playlists_skipped"] == 0


async def test_an_interrupted_playlist_is_redone(
    library: FakeLibraryGateway,
    make_use_case: Callable[..., ScanLibraryUseCase],
) -> None:
    """The reason the marker is separate: the snapshot matches, but no items were stored."""
    library.playlists = [make_playlist()]
    library.playlist_items = {PLAYLIST_ID: [make_playlist_track(make_track())]}

    await make_use_case().execute(ScanRequest(source=LibrarySource.my_playlists))

    assert library.items_requested == [PLAYLIST_ID]


async def test_force_ignores_the_snapshot(
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScanLibraryUseCase],
) -> None:
    repository.item_snapshots[PLAYLIST_ID] = "snap-1"
    library.playlists = [make_playlist()]
    library.playlist_items = {PLAYLIST_ID: [make_playlist_track(make_track())]}

    await make_use_case().execute(ScanRequest(source=LibrarySource.my_playlists, force=True))

    assert library.items_requested == [PLAYLIST_ID]


async def test_a_resumed_forced_sweep_goes_on_where_it_stopped(
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScanLibraryUseCase],
) -> None:
    playlists_named(library, "first", "second", "third")
    for name in ("first", "second", "third"):
        repository.item_snapshots[name] = "snap-1"
        repository.items_fetched_at[name] = ADDED
    request = ScanRequest(source=LibrarySource.my_playlists, force=True)
    one_playlist = RunLimits(max_units=1)

    await make_use_case(stop=StopController(one_playlist)).execute(request)
    task = await repository.get_task(repository.tasks[0].id)
    await make_use_case(stop=StopController(one_playlist)).execute(request, existing_task=task)

    assert library.items_requested == ["first", "second"]

    # Read in this task, but it has changed since.
    library.playlists[0] = make_playlist("first", snapshot="snap-2")
    task = await repository.get_task(repository.tasks[0].id)
    report = await make_use_case().execute(request, existing_task=task)

    assert report.status is TaskStatus.succeeded
    assert library.items_requested == ["first", "second", "first", "third"]


async def test_a_new_forced_sweep_reads_everything_again(
    library: FakeLibraryGateway,
    make_use_case: Callable[..., ScanLibraryUseCase],
) -> None:
    playlists_named(library, "first", "second")
    request = ScanRequest(source=LibrarySource.my_playlists, force=True)

    await make_use_case().execute(request)
    await make_use_case().execute(request)

    assert library.items_requested == ["first", "second"] * 2


# --- stopping ---------------------------------------------------------------


async def test_a_budget_stops_between_playlists(
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScanLibraryUseCase],
) -> None:
    library.playlists = [make_playlist(), make_playlist("second-playlist-id")]
    library.playlist_items = {PLAYLIST_ID: [], "second-playlist-id": []}
    stop = StopController(RunLimits(max_units=1))

    report = await make_use_case(stop=stop).execute(ScanRequest(source=LibrarySource.my_playlists))

    assert report.status is TaskStatus.partial
    assert report.stop_reason is StopReason.budget
    # The playlist it did reach is committed, not rolled back with the rest.
    assert set(repository.playlists) == {PLAYLIST_ID}
    assert repository.tasks[0].counters["playlists"] == 1


async def test_an_interrupt_finishes_the_task_rather_than_leaving_it_running(
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScanLibraryUseCase],
) -> None:
    library.playlists = [make_playlist(), make_playlist("second-playlist-id")]
    library.playlist_items = {PLAYLIST_ID: [], "second-playlist-id": []}
    stop = StopController()
    stop.request(StopReason.interrupted)

    report = await make_use_case(stop=stop).execute(ScanRequest(source=LibrarySource.my_playlists))

    assert report.status is TaskStatus.partial
    assert report.stop_reason is StopReason.interrupted
    assert repository.tasks[0].status is TaskStatus.partial
    assert repository.tasks[0].finished_at is not None


async def test_an_exhausted_quota_is_partial_not_failed(
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScanLibraryUseCase],
) -> None:
    library.playlists = [make_playlist()]
    library.playlist_failure = make_quota_error()

    report = await make_use_case().execute(ScanRequest(source=LibrarySource.my_playlists))

    assert report.status is TaskStatus.partial
    assert report.stop_reason is StopReason.quota
    assert repository.tasks[0].status is TaskStatus.partial
    assert repository.limits["me"].resets_at == QUOTA_RESETS_AT


# --- tracks that came with a saved album ------------------------------------


async def test_a_saved_albums_tracks_are_stored(
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScanLibraryUseCase],
) -> None:
    """They arrive inside the album payload, so keeping them costs nothing."""
    album = make_album(tracks=(make_track(),), tracks_total=1)
    library.saved_albums = [(album, ADDED)]

    report = await make_use_case().execute(ScanRequest(source=LibrarySource.saved_albums))

    assert report.counters["tracks"] == 1
    assert repository.tracks[TRACK_ID].name == "Airbag"
    assert repository.refs[ARTIST_ID].name == "Radiohead"


async def test_a_long_albums_remaining_tracks_are_paged_in(
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
    uow_factory: UnitOfWorkFactory,
) -> None:
    album = make_album(tracks=(make_track(),), tracks_total=2)
    library.saved_albums = [(album, ADDED)]
    # The listing starts from the first track, the one the album came with.
    gateway = FakeGateway(
        album_tracks={ALBUM_ID: [make_track(), make_track(source_id=sid(GUEST_ID))]}
    )

    report = await ScanLibraryUseCase(library, uow_factory, catalog=gateway).execute(
        ScanRequest(source=LibrarySource.saved_albums)
    )

    assert set(repository.tracks) == {TRACK_ID, GUEST_ID}
    assert report.counters["tracks"] == 2


async def test_a_complete_album_is_not_paged_again(
    library: FakeLibraryGateway,
    uow_factory: UnitOfWorkFactory,
) -> None:
    album = make_album(tracks=(make_track(),), tracks_total=1)
    library.saved_albums = [(album, ADDED)]
    gateway = FakeGateway(album_tracks={ALBUM_ID: [make_track(source_id=sid(GUEST_ID))]})

    await ScanLibraryUseCase(library, uow_factory, catalog=gateway).execute(
        ScanRequest(source=LibrarySource.saved_albums)
    )

    assert gateway.album_track_calls == []


# --- a playlist that cannot be read ------------------------------------------


def playlists_named(library: FakeLibraryGateway, *names: str) -> None:
    library.playlists = [make_playlist(name) for name in names]


async def test_an_unreadable_playlist_is_stepped_over(
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScanLibraryUseCase],
) -> None:
    playlists_named(library, "locked", "open")
    library.playlist_items = {
        "locked": [make_playlist_track(make_track(), position=1)],
        "open": [],
    }
    library.playlist_failures = {"locked": ScraperError("403 forbidden")}

    report = await make_use_case().execute(ScanRequest(source=LibrarySource.my_playlists))

    assert report.status is TaskStatus.partial
    assert report.error is not None
    assert "403 forbidden" in report.error
    assert report.attempt_counters["playlists_failed"] == 1
    assert set(repository.playlists) == {"locked", "open"}
    # Half a listing is not a listing: nothing of it is stored or vouched for.
    assert set(repository.playlist_tracks) == {"open"}
    assert set(repository.item_snapshots) == {"open"}
    assert TRACK_ID not in repository.tracks


@pytest.mark.parametrize("error", [ScraperError("offline"), DatabaseUnavailableError("offline")])
async def test_failures_in_a_row_end_the_run(
    library: FakeLibraryGateway,
    make_use_case: Callable[..., ScanLibraryUseCase],
    error: ScraperError,
) -> None:
    names = [f"p{i}" for i in range(MAX_CONSECUTIVE_FAILURES + 1)]
    playlists_named(library, *names)
    library.playlist_failure = error

    report = await make_use_case().execute(ScanRequest(source=LibrarySource.my_playlists))

    assert (report.status, report.transient) == (TaskStatus.failed, error.transient)
    assert library.items_requested == names[:MAX_CONSECUTIVE_FAILURES]
    assert report.attempt_counters["playlists_failed"] == MAX_CONSECUTIVE_FAILURES


async def test_refused_playlists_side_by_side_do_not_hide_the_ones_behind_them(
    library: FakeLibraryGateway,
    make_use_case: Callable[..., ScanLibraryUseCase],
) -> None:
    locked = [f"p{i}" for i in range(MAX_CONSECUTIVE_FAILURES + 1)]
    playlists_named(library, *locked, "open")
    library.playlist_failures = {n: PlaylistUnavailableError("403") for n in locked}

    report = await make_use_case().execute(ScanRequest(source=LibrarySource.my_playlists))

    assert report.status is TaskStatus.partial
    assert library.items_requested == [*locked, "open"]
    assert report.attempt_counters["playlists_failed"] == len(locked)


async def test_repeating_a_budgeted_sweep_moves_past_unchanged_playlists(
    library: FakeLibraryGateway,
    make_use_case: Callable[..., ScanLibraryUseCase],
) -> None:
    playlists_named(library, "first", "second")
    for _ in range(2):
        stop = StopController(RunLimits(max_units=1))
        await make_use_case(stop=stop).execute(ScanRequest(source=LibrarySource.my_playlists))

    assert library.items_requested == ["first", "second"]


async def test_a_success_resets_the_run_of_failures(
    library: FakeLibraryGateway,
    make_use_case: Callable[..., ScanLibraryUseCase],
) -> None:
    names = [f"p{i}" for i in range(2 * MAX_CONSECUTIVE_FAILURES - 1)]
    playlists_named(library, *names)
    readable = names[MAX_CONSECUTIVE_FAILURES - 1]
    library.playlist_failures = {n: ScraperError("403") for n in names if n != readable}

    report = await make_use_case().execute(ScanRequest(source=LibrarySource.my_playlists))

    assert report.status is TaskStatus.partial
    assert library.items_requested == names


async def test_a_lost_login_is_not_stepped_over(
    library: FakeLibraryGateway,
    make_use_case: Callable[..., ScanLibraryUseCase],
) -> None:
    playlists_named(library, "first", "second")
    library.playlist_failure = NotAuthorizedError("login revoked")

    report = await make_use_case().execute(ScanRequest(source=LibrarySource.my_playlists))

    assert report.status is TaskStatus.failed
    assert library.items_requested == ["first"]


async def test_a_spent_quota_is_not_stepped_over(
    library: FakeLibraryGateway,
    make_use_case: Callable[..., ScanLibraryUseCase],
) -> None:
    playlists_named(library, "first", "second")
    library.playlist_failure = make_quota_error()

    report = await make_use_case().execute(ScanRequest(source=LibrarySource.my_playlists))

    assert report.stop_reason is StopReason.quota
    assert library.items_requested == ["first"]


async def test_an_unreadable_playlist_does_not_use_up_the_playlist_budget(
    library: FakeLibraryGateway,
    make_use_case: Callable[..., ScanLibraryUseCase],
) -> None:
    """Otherwise every run with a budget of one would retry it and reach nothing else."""
    playlists_named(library, "locked", "open")
    library.playlist_failures = {"locked": ScraperError("403")}
    stop = StopController(RunLimits(max_units=1))

    await make_use_case(stop=stop).execute(ScanRequest(source=LibrarySource.my_playlists))

    assert library.items_requested == ["locked", "open"]


class Meter:
    """One request per listing of playlists and per playlist read, since this was made."""

    def __init__(self, library: FakeLibraryGateway) -> None:
        self._library = library
        self._before = self._spent()

    def _spent(self) -> int:
        return self._library.playlist_listings + len(self._library.items_requested)

    @property
    def request_count(self) -> int:
        return self._spent() - self._before


def one_request(library: FakeLibraryGateway) -> StopController:
    """Allow no more than the listing alone costs."""
    return StopController(RunLimits(max_requests=1), meter=Meter(library))


async def test_a_budget_the_listing_uses_up_still_reads_a_playlist(
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScanLibraryUseCase],
) -> None:
    playlists_named(library, "unchanged", "locked", "first", "second")
    repository.item_snapshots["unchanged"] = "snap-1"
    library.playlist_failures = {"locked": PlaylistUnavailableError("403")}
    request = ScanRequest(source=LibrarySource.my_playlists)

    report = await make_use_case(stop=one_request(library)).execute(request)

    assert (report.status, report.stop_reason) == (TaskStatus.partial, StopReason.budget)
    assert library.items_requested == ["locked", "first"]

    await make_use_case(stop=one_request(library)).execute(request)

    assert library.items_requested == ["locked", "first", "locked", "second"]


async def test_a_sweep_with_nothing_left_to_read_has_not_been_stopped(
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScanLibraryUseCase],
) -> None:
    """However small the budget: otherwise repeating the command would never end."""
    playlists_named(library, "first", "second")
    repository.item_snapshots.update(first="snap-1", second="snap-1")

    report = await make_use_case(stop=one_request(library)).execute(
        ScanRequest(source=LibrarySource.my_playlists)
    )

    assert (report.status, report.stop_reason) == (TaskStatus.succeeded, None)
    assert report.attempt_counters["playlists_skipped"] == 2


async def test_an_interrupt_stops_a_sweep_that_has_not_got_anywhere(
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScanLibraryUseCase],
) -> None:
    playlists_named(library, "unchanged", "first")
    repository.item_snapshots["unchanged"] = "snap-1"
    stop = one_request(library)

    class InterruptAtOnce(RecordingProgress):
        def advance(self, step: int = 1) -> None:  # noqa: ARG002
            stop.request(StopReason.interrupted)

    report = await make_use_case(stop=stop, progress=InterruptAtOnce()).execute(
        ScanRequest(source=LibrarySource.my_playlists)
    )

    assert (report.status, report.stop_reason) == (TaskStatus.partial, StopReason.interrupted)
    assert library.items_requested == []


# --- progress ----------------------------------------------------------------


async def test_each_stored_batch_advances_the_progress(
    library: FakeLibraryGateway,
    make_use_case: Callable[..., ScanLibraryUseCase],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("uyecat.app.scan_library.BATCH_SIZE", 2)
    library.followed = [make_artist(source_id=sid(f"artist-{i}"), name=f"A{i}") for i in range(4)]
    progress = RecordingProgress()

    await make_use_case(progress=progress).execute(
        ScanRequest(source=LibrarySource.followed_artists)
    )

    assert progress.calls == [("advance", 2), ("advance", 2)]


async def test_each_playlist_advances_the_progress_by_one(
    library: FakeLibraryGateway,
    make_use_case: Callable[..., ScanLibraryUseCase],
) -> None:
    playlists_named(library, "first", "second")
    progress = RecordingProgress()

    await make_use_case(progress=progress).execute(ScanRequest(source=LibrarySource.my_playlists))

    assert progress.calls == [("advance", 1), ("advance", 1)]
