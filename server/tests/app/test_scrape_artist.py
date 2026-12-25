from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime
from itertools import groupby
from uuid import UUID

import pytest

from tests.app.fakes import (
    FakeCatalogRepository,
    FakeUnitOfWork,
)
from uyecat.app.dto import (
    ScrapeReport,
    ScrapeRequest,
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
    QuotaExhaustedError,
)
from uyecat.domain.models import (
    AlbumGroup,
    ArtistAlbumLink,
    ArtistCredit,
    ExternalIds,
    Fetched,
    ScrapeTask,
    TaskStatus,
    Track,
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
    TRACK_ID,
    make_album,
    make_artist,
    make_link,
    make_quota_error,
    make_track,
    sid,
)
from uyecat_tests.fakes import (
    FakeGateway,
)

SECOND_ALBUM = "0000000000000000000009"


class CountingProgress:
    def __init__(self) -> None:
        self.total: int | None = None
        self.advanced = 0

    def set_total(self, total: int) -> None:
        self.total = total

    def advance(self, step: int = 1) -> None:
        self.advanced += step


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
    simplified = make_track(external_ids=ExternalIds())
    full = make_track()
    return FakeGateway(
        artist=make_artist(),
        links=[make_link()],
        albums={ALBUM_ID: make_album()},
        album_tracks={ALBUM_ID: [simplified]},
        full_tracks={TRACK_ID: full},
    )


@pytest.fixture
def use_case(gateway: FakeGateway, uow_factory: UnitOfWorkFactory) -> ScrapeArtistUseCase:
    return ScrapeArtistUseCase(gateway, uow_factory, parse_reference=parse_artist_ref)


def request_for(reference: str = ARTIST_ID, **overrides: object) -> ScrapeRequest:
    defaults: dict[str, object] = {
        "reference": reference,
        "market": "US",
        "include_groups": (AlbumGroup.album, AlbumGroup.appears_on),
    }
    return ScrapeRequest(**(defaults | overrides))  # type: ignore[arg-type]


async def test_a_full_run_persists_the_whole_chain(
    use_case: ScrapeArtistUseCase, repository: FakeCatalogRepository
) -> None:
    report = await use_case.execute(request_for())

    assert report.status is TaskStatus.succeeded
    assert repository.artists[ARTIST_ID].name == "Radiohead"
    assert list(repository.albums) == [ALBUM_ID]
    assert list(repository.links) == [(ARTIST_ID, ALBUM_ID)]
    assert list(repository.tracks) == [TRACK_ID]
    assert report.attempt_counters == {
        "releases_found": 1,
        "albums": 1,
        "albums_missing": 0,
        "tracks": 1,
        "tracks_missing": 0,
    }


async def test_the_run_is_recorded_as_running_then_finished(
    use_case: ScrapeArtistUseCase, repository: FakeCatalogRepository
) -> None:
    report = await use_case.execute(request_for())

    assert len(repository.tasks) == 1
    task = repository.tasks[0]
    assert task.id == report.task_id
    assert task.status is TaskStatus.succeeded
    assert task.finished_at is not None
    assert task.params["market"] == "US"
    assert task.params["include_groups"] == ["album", "appears_on"]


async def test_full_tracks_supply_the_isrc(
    use_case: ScrapeArtistUseCase, repository: FakeCatalogRepository
) -> None:
    await use_case.execute(request_for())

    assert repository.tracks[TRACK_ID].external_ids.isrc == "GBAYE9700001"


async def test_simplified_tracks_are_kept_when_the_extra_fetch_is_off(
    use_case: ScrapeArtistUseCase, repository: FakeCatalogRepository, gateway: FakeGateway
) -> None:
    await use_case.execute(request_for(fetch_full_tracks=False))

    assert repository.tracks[TRACK_ID].external_ids.isrc is None
    assert gateway.track_batches == []


async def test_tracks_can_be_skipped_entirely(
    use_case: ScrapeArtistUseCase, repository: FakeCatalogRepository
) -> None:
    report = await use_case.execute(request_for(fetch_tracks=False))

    assert repository.tracks == {}
    assert report.counters["tracks"] == 0


async def test_tracks_are_bound_to_the_release_they_were_walked_from(
    gateway: FakeGateway, uow_factory: UnitOfWorkFactory, repository: FakeCatalogRepository
) -> None:
    gateway.full_tracks[TRACK_ID] = make_track(album_source_id=sid("some-canonical-album"))

    await ScrapeArtistUseCase(gateway, uow_factory, parse_reference=parse_artist_ref).execute(
        request_for()
    )

    assert repository.tracks[TRACK_ID].album_source_id.value == ALBUM_ID


async def test_collaborators_are_stored_as_placeholders(
    gateway: FakeGateway, uow_factory: UnitOfWorkFactory, repository: FakeCatalogRepository
) -> None:
    guest = ArtistCredit(source_id=sid(GUEST_ID), name="Guest Player")
    gateway.full_tracks[TRACK_ID] = make_track(
        artists=(ArtistCredit(source_id=sid(ARTIST_ID), name="Radiohead"), guest)
    )

    await ScrapeArtistUseCase(gateway, uow_factory, parse_reference=parse_artist_ref).execute(
        request_for()
    )

    assert GUEST_ID in repository.refs


async def test_a_name_reference_is_resolved_through_search(
    gateway: FakeGateway, uow_factory: UnitOfWorkFactory
) -> None:
    gateway.search_results = [make_artist()]

    report = await ScrapeArtistUseCase(
        gateway, uow_factory, parse_reference=parse_artist_ref
    ).execute(request_for("Radiohead"))

    assert gateway.searched == ["Radiohead"]
    assert report.artist.source_id.value == ARTIST_ID


async def test_an_unresolvable_name_raises(
    gateway: FakeGateway, uow_factory: UnitOfWorkFactory
) -> None:
    gateway.search_results = []

    with pytest.raises(ArtistNotFoundError):
        await ScrapeArtistUseCase(gateway, uow_factory, parse_reference=parse_artist_ref).execute(
            request_for("Nobody At All")
        )


async def test_a_dry_run_writes_nothing_but_still_counts(
    use_case: ScrapeArtistUseCase, repository: FakeCatalogRepository
) -> None:
    report = await use_case.execute(request_for(dry_run=True))

    assert report.dry_run is True
    assert report.status is TaskStatus.succeeded
    assert report.attempt_counters == {"releases_found": 1}
    assert repository.artists == {}
    assert repository.tasks == []


async def test_a_missing_release_marks_the_run_partial(
    gateway: FakeGateway, uow_factory: UnitOfWorkFactory
) -> None:
    gateway.links.append(
        make_link(album_source_id=sid(SECOND_ALBUM), album_group=AlbumGroup.appears_on)
    )

    report = await ScrapeArtistUseCase(
        gateway, uow_factory, parse_reference=parse_artist_ref
    ).execute(request_for())

    assert report.status is TaskStatus.partial
    assert report.attempt_counters["albums_missing"] == 1


async def test_a_short_track_list_marks_the_run_partial_but_is_not_asked_for_again(
    use_case: ScrapeArtistUseCase, gateway: FakeGateway, repository: FakeCatalogRepository
) -> None:
    """The source answered in full; it just does not have the tracks it counted."""
    gateway.albums = {ALBUM_ID: make_album(tracks_total=2)}
    request = request_for(fetch_full_tracks=False)

    report = await use_case.execute(request)

    assert report.status is TaskStatus.partial
    assert report.attempt_counters["tracks_missing"] == 1
    assert repository.album_completions
    assert (ARTIST_ID, request.profile.key) in repository.completions


async def test_links_are_stored_only_for_releases_that_resolved(
    gateway: FakeGateway, uow_factory: UnitOfWorkFactory, repository: FakeCatalogRepository
) -> None:
    gateway.links.append(
        make_link(album_source_id=sid(SECOND_ALBUM), album_group=AlbumGroup.appears_on)
    )

    await ScrapeArtistUseCase(gateway, uow_factory, parse_reference=parse_artist_ref).execute(
        request_for()
    )

    assert list(repository.links) == [(ARTIST_ID, ALBUM_ID)]


async def test_an_upstream_failure_marks_the_run_failed(
    gateway: FakeGateway, uow_factory: UnitOfWorkFactory, repository: FakeCatalogRepository
) -> None:
    gateway.fail_on_album = ALBUM_ID

    with pytest.raises(RuntimeError, match="upstream exploded"):
        await ScrapeArtistUseCase(gateway, uow_factory, parse_reference=parse_artist_ref).execute(
            request_for()
        )

    assert repository.tasks[0].status is TaskStatus.failed


async def test_include_groups_filter_the_walk(
    gateway: FakeGateway, uow_factory: UnitOfWorkFactory
) -> None:
    gateway.links = [make_link(album_group=AlbumGroup.appears_on)]

    report = await ScrapeArtistUseCase(
        gateway, uow_factory, parse_reference=parse_artist_ref
    ).execute(request_for(include_groups=(AlbumGroup.album,)))

    assert report.attempt_counters["releases_found"] == 0


async def test_raw_payloads_can_be_turned_off(
    use_case: ScrapeArtistUseCase, repository: FakeCatalogRepository
) -> None:
    await use_case.execute(request_for(store_raw_payloads=False))

    assert repository.raw == []


async def test_raw_payloads_cover_artist_album_and_track(
    use_case: ScrapeArtistUseCase, repository: FakeCatalogRepository
) -> None:
    await use_case.execute(request_for())

    assert {payload.entity_type.value for payload in repository.raw} == {
        "artist",
        "album",
        "track",
    }


async def test_releases_are_fetched_in_batches(
    gateway: FakeGateway, uow_factory: UnitOfWorkFactory
) -> None:
    for index in range(5):
        album_id = f"album-{index}"
        gateway.links.append(make_link(album_source_id=sid(album_id)))
        gateway.albums[album_id] = make_album(source_id=sid(album_id))

    await ScrapeArtistUseCase(
        gateway, uow_factory, album_batch_size=2, parse_reference=parse_artist_ref
    ).execute(request_for())

    assert [len(batch) for batch in gateway.album_batches] == [2, 2, 2]


async def test_progress_is_reported_per_release(
    gateway: FakeGateway, uow_factory: UnitOfWorkFactory
) -> None:
    progress = CountingProgress()
    for index in range(3):
        album_id = f"album-{index}"
        gateway.links.append(make_link(album_source_id=sid(album_id)))
        gateway.albums[album_id] = make_album(source_id=sid(album_id))

    await ScrapeArtistUseCase(
        gateway, uow_factory, progress=progress, parse_reference=parse_artist_ref
    ).execute(request_for())

    assert progress.total == 4
    assert progress.advanced == 4


async def test_an_exhausted_quota_is_not_the_artists_fault(
    gateway: FakeGateway,
    repository: FakeCatalogRepository,
    uow_factory: UnitOfWorkFactory,
) -> None:
    """It must escape: a failed report here would tell `deepen` to try the next artist."""
    gateway.album_failure = make_quota_error("/albums")

    with pytest.raises(QuotaExhaustedError):
        await ScrapeArtistUseCase(gateway, uow_factory, parse_reference=parse_artist_ref).execute(
            ScrapeRequest(reference=ARTIST_ID), parent_id=UUID(int=1)
        )

    # The task is still closed rather than left saying `running`.
    assert repository.tasks[0].status is TaskStatus.partial
    assert repository.tasks[0].finished_at is not None


async def test_a_child_resumed_by_itself_ends_partial_on_a_spent_quota(
    gateway: FakeGateway, repository: FakeCatalogRepository, uow_factory: UnitOfWorkFactory
) -> None:
    """No `deepen` is waiting for the error then: `task resume` would only exit with it."""
    gateway.album_failure = make_quota_error("/albums")
    use_case = ScrapeArtistUseCase(gateway, uow_factory, parse_reference=parse_artist_ref)
    with pytest.raises(QuotaExhaustedError):
        await use_case.execute(request_for(), parent_id=UUID(int=1))
    [child] = repository.tasks
    assert child.parent_id == UUID(int=1)

    # Another run, so nothing has asked it to stop yet.
    use_case = ScrapeArtistUseCase(gateway, uow_factory, parse_reference=parse_artist_ref)
    report = await use_case.execute(
        request_for(), existing_task=child, fresh_since=child.started_at
    )

    assert (report.status, report.stop_reason) == (TaskStatus.partial, StopReason.quota)
    assert report.error is not None
    [task] = repository.tasks
    assert (task.status, task.error) == (TaskStatus.partial, report.error)


@pytest.mark.parametrize("reference", [ARTIST_ID, "Radiohead"])
async def test_a_refusal_before_the_task_exists_is_remembered(
    gateway: FakeGateway,
    repository: FakeCatalogRepository,
    uow_factory: UnitOfWorkFactory,
    reference: str,
) -> None:
    gateway.search_results = [make_artist()]
    gateway.artist_failure = make_quota_error("/artists/abc")
    use_case = ScrapeArtistUseCase(gateway, uow_factory, parse_reference=parse_artist_ref)

    with pytest.raises(QuotaExhaustedError):
        await use_case.execute(ScrapeRequest(reference=reference, dry_run=True))
    assert repository.limits == {}

    with pytest.raises(QuotaExhaustedError):
        await use_case.execute(ScrapeRequest(reference=reference))
    assert list(repository.limits) == ["artists"]
    assert repository.tasks == []


async def test_an_upstream_that_reads_no_album_fails_the_artist(
    gateway: FakeGateway,
    uow_factory: UnitOfWorkFactory,
) -> None:
    discography(gateway, MAX_CONSECUTIVE_FAILURES)
    gateway.album_failure = CatalogUnavailableError("upstream exploded")

    report = await ScrapeArtistUseCase(
        gateway, uow_factory, parse_reference=parse_artist_ref
    ).execute(ScrapeRequest(reference=ARTIST_ID))

    assert (report.status, report.error) == (TaskStatus.failed, "upstream exploded")


async def test_an_unreadable_album_is_stepped_over_and_tried_again(
    use_case: ScrapeArtistUseCase, gateway: FakeGateway, repository: FakeCatalogRepository
) -> None:
    ids = discography(gateway, 3)
    request = request_for(fetch_full_tracks=False)
    gateway.album_failures = {ids[1]: CatalogUnavailableError("502")}

    first = await use_case.execute(request)

    assert (first.status, first.error) == (TaskStatus.partial, None)
    assert first.attempt_counters["albums_failed"] == 1
    assert sorted(repository.albums) == [ids[0], ids[2]]
    assert sorted(album for _, album in repository.links) == [ids[0], ids[2]]
    assert repository.completions == {}  # so that `deepen` comes back

    gateway.album_failures = {}
    gateway.album_batches.clear()
    task = repository.tasks[0]
    second = await use_case.execute(request, existing_task=task, fresh_since=task.started_at)

    assert gateway.album_batches == [[ids[1]]]
    assert second.status is TaskStatus.succeeded
    assert second.counters["albums"] == 3
    assert (ARTIST_ID, request.profile.key) in repository.completions


async def test_resume_does_not_keep_old_missing_counts(
    gateway: FakeGateway, repository: FakeCatalogRepository, uow_factory: UnitOfWorkFactory
) -> None:
    gateway.albums.clear()
    first = await ScrapeArtistUseCase(
        gateway, uow_factory, parse_reference=parse_artist_ref
    ).execute(ScrapeRequest(reference=ARTIST_ID))
    assert first.status is TaskStatus.partial
    gateway.albums[ALBUM_ID] = make_album()
    second = await ScrapeArtistUseCase(
        gateway, uow_factory, parse_reference=parse_artist_ref
    ).execute(ScrapeRequest(reference=ARTIST_ID), existing_task=repository.tasks[0])
    assert second.status is TaskStatus.succeeded
    assert second.attempt_counters["albums_missing"] == 0
    assert second.counters["albums"] == 1


async def test_stop_before_album_batch_keeps_it_unfetched(
    gateway: FakeGateway, repository: FakeCatalogRepository, uow_factory: UnitOfWorkFactory
) -> None:
    stop = StopController()
    stop.request(StopReason.interrupted)
    report = await ScrapeArtistUseCase(
        gateway, uow_factory, stop=stop, parse_reference=parse_artist_ref
    ).execute(ScrapeRequest(reference=ARTIST_ID))
    assert report.status is TaskStatus.partial
    assert gateway.album_batches == []
    assert repository.completions == {}


async def test_quota_mid_batch_does_not_count_unsaved_albums(
    gateway: FakeGateway,
    repository: FakeCatalogRepository,
    uow_factory: UnitOfWorkFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def refuse(_track_ids: Sequence[str]) -> list[Fetched[Track]]:
        raise make_quota_error("/tracks")

    monkeypatch.setattr(gateway, "get_tracks", refuse)
    report = await ScrapeArtistUseCase(
        gateway, uow_factory, parse_reference=parse_artist_ref
    ).execute(ScrapeRequest(reference=ARTIST_ID))
    assert report.status is TaskStatus.partial
    assert report.counters.get("albums", 0) == 0
    assert repository.albums == {}
    assert repository.completions == {}


# --- continuing -------------------------------------------------------------


def discography(gateway: FakeGateway, size: int) -> list[str]:
    ids = [f"album-{index}" for index in range(size)]
    gateway.links = [make_link(album_source_id=sid(value)) for value in ids]
    gateway.albums = {value: make_album(source_id=sid(value)) for value in ids}
    return ids


class Meter:
    """Counts as spent whatever the walk needs before its first album."""

    request_count = 100


async def test_a_resumed_scrape_advances_on_any_budget(
    gateway: FakeGateway, repository: FakeCatalogRepository, uow_factory: UnitOfWorkFactory
) -> None:
    ids = discography(gateway, 5)

    async def attempt(task: ScrapeTask | None = None) -> ScrapeReport:
        use_case = ScrapeArtistUseCase(
            gateway,
            uow_factory,
            album_batch_size=2,
            stop=StopController(RunLimits(max_requests=1), meter=Meter()),
            parse_reference=parse_artist_ref,
        )
        return await use_case.execute(
            request_for(), existing_task=task, fresh_since=task.started_at if task else None
        )

    reports = [await attempt()]
    while reports[-1].status is TaskStatus.partial:
        assert reports[-1].stop_reason is StopReason.budget
        assert len(reports) < 5
        reports.append(await attempt(repository.tasks[0]))

    assert [r.attempt_counters.get("albums_skipped") for r in reports] == [None, 2, 4]
    assert reports[-1].status is TaskStatus.succeeded
    assert reports[-1].counters["albums"] == 5
    assert "albums_skipped" not in reports[-1].counters
    # Every album was fetched once.
    assert sorted(value for batch in gateway.album_batches for value in batch) == ids


async def test_a_walk_that_has_ended_is_not_reported_as_cut_short(
    gateway: FakeGateway, uow_factory: UnitOfWorkFactory
) -> None:
    """Or whoever goes on after a budget would do so for ever, for an album that is gone."""
    *_, last = discography(gateway, 3)
    del gateway.albums[last]
    use_case = ScrapeArtistUseCase(
        gateway,
        uow_factory,
        stop=StopController(RunLimits(max_requests=1), meter=Meter()),
        parse_reference=parse_artist_ref,
    )

    report = await use_case.execute(request_for())

    assert report.attempt_counters["albums_missing"] == 1
    assert (report.status, report.stop_reason) == (TaskStatus.partial, None)


async def test_a_new_scrape_fetches_everything_again(
    gateway: FakeGateway, uow_factory: UnitOfWorkFactory
) -> None:
    use_case = ScrapeArtistUseCase(gateway, uow_factory, parse_reference=parse_artist_ref)

    await use_case.execute(request_for())
    await use_case.execute(request_for())

    assert gateway.album_batches == [[ALBUM_ID], [ALBUM_ID]]


async def test_a_skipped_album_is_still_linked_to_the_artist_and_the_task(
    gateway: FakeGateway, repository: FakeCatalogRepository, uow_factory: UnitOfWorkFactory
) -> None:
    use_case = ScrapeArtistUseCase(gateway, uow_factory, parse_reference=parse_artist_ref)
    before = datetime.now(UTC)
    first = await use_case.execute(request_for())
    repository.links.clear()

    second = await use_case.execute(request_for(), fresh_since=before)

    assert second.attempt_counters == {"releases_found": 1, "albums_skipped": 1}
    assert list(repository.links) == [(ARTIST_ID, ALBUM_ID)]
    linked = {
        task_id: {(link.entity_type, link.entity_id) for link in links}
        for task_id, links in groupby(
            sorted(repository.entity_links.values(), key=lambda link: str(link.task_id)),
            key=lambda link: link.task_id,
        )
    }
    assert linked[second.task_id] == linked[first.task_id]


@pytest.mark.parametrize(
    ("stored", "wanted", "fetched_again"),
    [
        ({"fetch_full_tracks": True}, {"fetch_full_tracks": False}, False),
        ({"fetch_full_tracks": False}, {"fetch_full_tracks": True}, True),
        ({"fetch_tracks": False}, {"fetch_full_tracks": False}, True),
        ({"fetch_full_tracks": False}, {"fetch_tracks": False}, False),
        ({"market": "US"}, {"market": "GB"}, True),
    ],
)
async def test_only_an_album_stored_as_fully_is_skipped(
    gateway: FakeGateway,
    uow_factory: UnitOfWorkFactory,
    stored: dict[str, object],
    wanted: dict[str, object],
    fetched_again: bool,
) -> None:
    use_case = ScrapeArtistUseCase(gateway, uow_factory, parse_reference=parse_artist_ref)
    before = datetime.now(UTC)
    await use_case.execute(request_for(ARTIST_ID, **stored))

    await use_case.execute(request_for(ARTIST_ID, **wanted), fresh_since=before)

    assert len(gateway.album_batches) == (2 if fetched_again else 1)


# --- quota while listing ----------------------------------------------------


@pytest.fixture
def listing_quota(gateway: FakeGateway, monkeypatch: pytest.MonkeyPatch) -> None:
    """Refuse part way through the artist's release listing."""

    async def refuse(
        _artist_id: str, _groups: Sequence[AlbumGroup]
    ) -> AsyncIterator[ArtistAlbumLink]:
        yield make_link()
        raise make_quota_error("/artists/abc/albums")

    monkeypatch.setattr(gateway, "iter_artist_albums", refuse)


@pytest.mark.usefixtures("listing_quota")
async def test_quota_while_listing_closes_the_task_as_partial(
    use_case: ScrapeArtistUseCase, gateway: FakeGateway, repository: FakeCatalogRepository
) -> None:
    report = await use_case.execute(request_for())

    assert report.status is TaskStatus.partial
    assert report.stop_reason is StopReason.quota
    assert report.error is not None
    [task] = repository.tasks
    assert task.status is TaskStatus.partial
    assert task.finished_at is not None
    assert task.error == report.error
    assert list(repository.limits) == ["artists"]
    # A cut listing is not walked: nothing is fetched and the artist stays owed.
    assert gateway.album_batches == []
    assert repository.completions == {}


@pytest.mark.usefixtures("listing_quota")
async def test_quota_while_listing_a_child_escapes_after_closing_its_task(
    use_case: ScrapeArtistUseCase, repository: FakeCatalogRepository
) -> None:
    with pytest.raises(QuotaExhaustedError):
        await use_case.execute(request_for(), parent_id=UUID(int=1))

    [task] = repository.tasks
    assert task.status is TaskStatus.partial
    assert task.finished_at is not None
    assert list(repository.limits) == ["artists"]


@pytest.mark.usefixtures("listing_quota")
async def test_quota_while_listing_in_a_dry_run_raises_and_writes_nothing(
    use_case: ScrapeArtistUseCase, repository: FakeCatalogRepository
) -> None:
    with pytest.raises(QuotaExhaustedError):
        await use_case.execute(request_for(dry_run=True))

    assert repository.tasks == []
    assert repository.limits == {}
