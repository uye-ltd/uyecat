"""Stored parameter decoding is application logic independent of the CLI."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest

from tests.app.fakes import (
    FakeCatalogRepository,
    FakeLibraryGateway,
    FakeUnitOfWork,
    RecordingProgress,
)
from uyecat.app.dto import (
    ScrapeRequest,
)
from uyecat.app.progress import (
    NullProgressReporter,
)
from uyecat.app.scan_library import (
    LibrarySource,
    ScanLibraryUseCase,
    ScanReport,
    ScanRequest,
)
from uyecat.app.scrape_artist import (
    ScrapeArtistUseCase,
)
from uyecat.app.scrape_bandcamp import (
    BandcampAccountRequest,
    BandcampArtistRequest,
    BandcampLabelRequest,
    BandcampReleaseRequest,
)
from uyecat.app.scrape_label import (
    LabelReport,
    LabelRequest,
    ScrapeLabelUseCase,
)
from uyecat.app.stop import (
    RunLimits,
    StopController,
)
from uyecat.app.task_requests import (
    TaskResumeError,
)
from uyecat.domain.models import (
    PlaylistFilter,
    SearchPage,
    TaskKind,
    TaskSource,
    TaskStatus,
)
from uyecat.domain.ports import (
    ProgressReporter,
    UnitOfWork,
    UnitOfWorkFactory,
)
from uyecat.infra.spotify.refs import (
    parse_artist_ref,
)
from uyecat_tests.factories import (
    ARTIST_ID,
    GUEST_ID,
    make_album,
    make_artist,
    make_link,
    make_playlist,
    make_playlist_track,
    make_task,
    make_track,
    sid,
)
from uyecat_tests.fakes import (
    FakeGateway,
)
from uyemanager.app.deepen import (
    DeepenReport,
    DeepenRequest,
    DeepenUseCase,
)
from uyemanager.app.resume import (
    BandcampResumeSpec,
    ResumeSpec,
    ResumeTaskUseCase,
    SpotifyResumeReport,
    prepare_resume,
)


@pytest.mark.parametrize(
    ("kind", "params"),
    [
        (TaskKind.artist_catalog, {"market": "GB"}),
        (TaskKind.label, {"label": "Warp", "years": [2000, 2020]}),
        (TaskKind.deepen, {"sources": ["saved_tracks"], "scope": "primary"}),
        (TaskKind.saved_tracks, {"source": "saved_tracks"}),
    ],
)
async def test_resume_decodes_each_kind(kind: TaskKind, params: dict[str, Any]) -> None:
    store = FakeCatalogRepository()
    task = make_task(kind=kind, status=TaskStatus.partial, params=params)
    await store.save_task(task)
    spec = await prepare_resume(
        lambda task_id=None: FakeUnitOfWork(store, task_id=task_id),
        task.id,
        False,
        ScrapeRequest(reference=""),
    )
    assert isinstance(spec, ResumeSpec)
    assert spec.task.id == task.id
    if kind is TaskKind.artist_catalog:
        assert spec.request.market == "GB"


async def test_the_choice_of_artists_of_a_deepen_task_survives() -> None:
    store = FakeCatalogRepository()
    request = DeepenRequest(
        sources=(TaskKind.my_playlists, TaskKind.playlist),
        stale_after=timedelta(0),
        playlists=PlaylistFilter(owner_id="me", playlist_id="mine"),
        albums_fresh_since=datetime(1970, 1, 1, tzinfo=UTC),
    )
    factory = factory_for(store)
    artist = ScrapeArtistUseCase(FakeGateway(), factory, parse_reference=parse_artist_ref)
    report = await DeepenUseCase(artist, factory).execute(request)
    store.tasks[0].status = TaskStatus.partial

    spec = await prepare_resume(factory, report.task_id, False, ScrapeRequest(reference=""))

    assert spec.request == request


@pytest.mark.parametrize("kind", [TaskKind.artist_catalog, TaskKind.label])
async def test_an_older_date_lets_a_task_pass_over_albums_stored_before_it(kind: TaskKind) -> None:
    """How a job looks for new releases only: the task is new, the albums are not."""
    store, gateway = FakeCatalogRepository(), catalog_gateway()
    first = make_task(kind=kind, target=ARTIST_ID, params={"label": "Warp"})
    await store.save_task(first)
    await resume(store, first.id, gateway, force=True)
    gateway.album_batches.clear()
    later = datetime.now(UTC) + timedelta(days=1)
    params = {"label": "Warp", "fresh_since": "1970-01-01T00:00:00+00:00"}
    for task_id, extra in ((UUID(int=1), {"label": "Warp"}), (UUID(int=2), params)):
        await store.save_task(
            make_task(id=task_id, kind=kind, started_at=later, target=ARTIST_ID, params=extra)
        )

    await resume(store, UUID(int=2), gateway, force=True)
    assert gateway.album_batches == []

    await resume(store, UUID(int=1), gateway, force=True)
    assert gateway.album_batches == [list(ALBUMS)]


async def test_invalid_saved_parameters_fail_before_reopening() -> None:
    store = FakeCatalogRepository()
    task = make_task(
        kind=TaskKind.label,
        status=TaskStatus.partial,
        params={"label": "Warp", "years": ["bad", 2020]},
    )
    await store.save_task(task)
    with pytest.raises(TaskResumeError, match="invalid parameters"):
        await prepare_resume(
            lambda task_id=None: FakeUnitOfWork(store, task_id=task_id),
            task.id,
            False,
            ScrapeRequest(reference=""),
        )
    assert store.tasks[0].status is TaskStatus.partial


@pytest.mark.parametrize(
    ("kind", "target", "request_type"),
    [
        (TaskKind.account, "https://label.example.com", BandcampAccountRequest),
        (TaskKind.release, "https://label.example.com/album/x", BandcampReleaseRequest),
        (TaskKind.artist, "Benedict Drew", BandcampArtistRequest),
        (TaskKind.label, "AMPLIFY 2020", BandcampLabelRequest),
    ],
)
async def test_bandcamp_tasks_decode_to_their_request(
    kind: TaskKind, target: str, request_type: type[object]
) -> None:
    store = FakeCatalogRepository()
    task = make_task(
        source=TaskSource.bandcamp,
        kind=kind,
        target=target,
        status=TaskStatus.partial,
        params={
            "force": True,
            "refresh": True,
            "store_raw_payloads": False,
            "exact": True,
            "account_url": "https://label.example.com",
            "account_id": 7,
            "strict": True,
            "with_features": False,
        },
    )
    await store.save_task(task)

    spec = await prepare_resume(
        lambda task_id=None: FakeUnitOfWork(store, task_id=task_id),
        task.id,
        False,
        ScrapeRequest(reference=""),
    )

    assert isinstance(spec, BandcampResumeSpec)
    assert isinstance(spec.request, request_type)
    assert spec.request.store_raw_payloads is False
    if isinstance(
        spec.request, (BandcampAccountRequest, BandcampArtistRequest, BandcampLabelRequest)
    ):
        assert spec.request.force is True
        assert spec.request.refresh is True
    if isinstance(spec.request, (BandcampArtistRequest, BandcampLabelRequest)):
        assert spec.request.name == target
        assert spec.request.exact is True
        assert spec.request.account_url == "https://label.example.com"
        assert spec.request.account_id == 7
        if isinstance(spec.request, BandcampArtistRequest):
            assert spec.request.strict is True
            assert spec.request.with_features is False
    else:
        assert spec.request.url == target


# --- running a resumed task -------------------------------------------------

ALBUMS = ("album-1", "album-2")


def factory_for(store: FakeCatalogRepository) -> UnitOfWorkFactory:
    def factory(task_id: UUID | None = None) -> UnitOfWork:
        return FakeUnitOfWork(store, task_id=task_id)

    return factory


def catalog_gateway() -> FakeGateway:
    return FakeGateway(
        artist=make_artist(),
        links=[make_link(album_source_id=sid(value)) for value in ALBUMS],
        albums={value: make_album(source_id=sid(value), label="Warp") for value in ALBUMS},
        label_hits={"Warp": [SearchPage(source_ids=tuple(sid(value) for value in ALBUMS))]},
    )


async def resume(
    store: FakeCatalogRepository,
    task_id: UUID,
    gateway: FakeGateway,
    library: FakeLibraryGateway | None = None,
    *,
    allow_undocumented: bool = True,
    force: bool = False,
    progress: ProgressReporter | None = None,
) -> SpotifyResumeReport:
    factory = factory_for(store)
    spec = await prepare_resume(factory, task_id, force, ScrapeRequest(reference=""))
    assert isinstance(spec, ResumeSpec)
    return await ResumeTaskUseCase(
        gateway,
        library or FakeLibraryGateway(),
        factory,
        parse_reference=parse_artist_ref,
        stop=StopController(),
        progress=progress or NullProgressReporter(),
        allow_undocumented=allow_undocumented,
    ).execute(spec)


async def stopped_label_task(store: FakeCatalogRepository, gateway: FakeGateway) -> UUID:
    """Run a label scrape that a budget cuts off after its first album."""
    report = await ScrapeLabelUseCase(
        gateway,
        factory_for(store),
        batch_size=1,
        stop=StopController(RunLimits(max_units=1)),
    ).execute(LabelRequest(label="Warp", fetch_tracks=False))
    assert report.status is TaskStatus.partial
    return report.task_id


async def test_resuming_a_label_task_fetches_only_what_is_left() -> None:
    store, gateway = FakeCatalogRepository(), catalog_gateway()
    task_id = await stopped_label_task(store, gateway)

    report = await resume(store, task_id, gateway)

    assert isinstance(report, LabelReport)
    assert report.task_id == task_id
    assert report.status is TaskStatus.succeeded
    assert gateway.album_batches == [["album-1"], ["album-2"]]
    assert set(store.albums) == set(ALBUMS)
    assert [task.status for task in store.tasks] == [TaskStatus.succeeded]


async def test_resuming_a_label_task_needs_the_undocumented_search_allowed() -> None:
    store, gateway = FakeCatalogRepository(), catalog_gateway()
    task_id = await stopped_label_task(store, gateway)
    searches = len(gateway.label_searches)

    with pytest.raises(TaskResumeError, match="UYECAT_ALLOW_UNDOCUMENTED"):
        await resume(store, task_id, gateway, allow_undocumented=False)

    assert len(gateway.label_searches) == searches
    assert store.tasks[0].status is TaskStatus.partial


async def test_resuming_a_deepen_task_walks_the_artists_still_owed() -> None:
    store, gateway = FakeCatalogRepository(), catalog_gateway()
    factory = factory_for(store)
    followed = [make_artist(source_id=sid(value)) for value in (ARTIST_ID, GUEST_ID)]
    await ScanLibraryUseCase(FakeLibraryGateway(followed=followed), factory).execute(
        ScanRequest(source=LibrarySource.followed_artists)
    )
    stop = StopController(RunLimits(max_units=1))
    gateway.links = [
        make_link(artist_source_id=artist.source_id, album_source_id=sid(ALBUMS[0]))
        for artist in followed
    ]
    first = await DeepenUseCase(
        ScrapeArtistUseCase(gateway, factory, parse_reference=parse_artist_ref, stop=stop),
        factory,
        stop=stop,
    ).execute(DeepenRequest(sources=(TaskKind.followed_artists,)))
    assert first.status is TaskStatus.partial

    progress = RecordingProgress()

    report = await resume(store, first.task_id, gateway, progress=progress)

    assert isinstance(report, DeepenReport)
    # Of the artists only: their releases are not among them.
    assert progress.calls == [("total", 2), ("advance", 1), ("advance", 1)]
    assert report.task_id == first.task_id
    assert report.status is TaskStatus.succeeded
    assert report.counters["artists"] == 2
    assert gateway.artist_calls == 2
    assert {artist for artist, _ in store.completions} == {ARTIST_ID, GUEST_ID}


async def test_resuming_a_library_task_reads_the_playlists_left_over() -> None:
    store = FakeCatalogRepository()
    library = FakeLibraryGateway(
        playlists=[make_playlist(source_id=sid(value)) for value in ("first", "second")],
        playlist_items={
            value: [make_playlist_track(make_track(source_id=sid(f"track-{value}")))]
            for value in ("first", "second")
        },
    )
    first = await ScanLibraryUseCase(
        library, factory_for(store), stop=StopController(RunLimits(max_units=1))
    ).execute(ScanRequest(source=LibrarySource.my_playlists))
    assert first.status is TaskStatus.partial

    report = await resume(store, first.task_id, FakeGateway(), library)

    assert isinstance(report, ScanReport)
    assert report.task_id == first.task_id
    assert report.status is TaskStatus.succeeded
    assert library.items_requested == ["first", "second"]
    assert set(store.playlist_tracks) == {"first", "second"}
