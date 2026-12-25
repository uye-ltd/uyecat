"""Scraping a label: which candidates are confirmed, and what happens to the rest."""

from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID

import pytest

from tests.app.fakes import (
    FakeCatalogRepository,
    FakeUnitOfWork,
    RecordingProgress,
)
from uyecat.app.estimates import (
    ReadRates,
)
from uyecat.app.scrape_label import (
    LabelRequest,
    ScrapeLabelUseCase,
)
from uyecat.app.stop import (
    RunLimits,
    StopController,
    StopReason,
)
from uyecat.domain.errors import (
    CatalogUnavailableError,
)
from uyecat.domain.models import (
    EntityType,
    SearchPage,
    TaskEntityRole,
    TaskKind,
    TaskStatus,
)
from uyecat.domain.ports import (
    UnitOfWork,
    UnitOfWorkFactory,
)
from uyecat_tests.factories import (
    ALBUM_ID,
    GUEST_ID,
    QUOTA_RESETS_AT,
    make_album,
    make_quota_error,
    make_track,
    sid,
)
from uyecat_tests.fakes import (
    FakeGateway,
)

NOW = datetime(2026, 9, 20, tzinfo=UTC)
LABEL = "Warp"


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
    return FakeGateway()


@pytest.fixture
def make_use_case(
    gateway: FakeGateway, uow_factory: UnitOfWorkFactory
) -> Callable[..., ScrapeLabelUseCase]:
    def build(stop: StopController | None = None, batch_size: int = 20) -> ScrapeLabelUseCase:
        return ScrapeLabelUseCase(
            gateway, uow_factory, batch_size=batch_size, stop=stop, clock=lambda: NOW
        )

    return build


def offer(gateway: FakeGateway, *album_ids: str, truncated: bool = False) -> None:
    """Make a label search return these candidates, one page."""
    gateway.label_hits[LABEL] = [
        SearchPage(source_ids=tuple(sid(value) for value in album_ids), truncated=truncated)
    ]


def role_of(repository: FakeCatalogRepository, value: str) -> TaskEntityRole:
    internal = repository.internal_ids[(EntityType.album, value)]
    link = next(
        link
        for link in repository.entity_links.values()
        if link.entity_type is EntityType.album and link.entity_id == internal
    )
    return link.role


# --- confirming -------------------------------------------------------------


async def test_a_confirmed_album_is_a_member_of_the_label(
    gateway: FakeGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScrapeLabelUseCase],
) -> None:
    gateway.albums = {ALBUM_ID: make_album(label="Warp Records")}
    offer(gateway, ALBUM_ID)

    report = await make_use_case().execute(LabelRequest(label=LABEL))

    assert report.counters["confirmed"] == 1
    assert report.counters["rejected"] == 0
    assert role_of(repository, ALBUM_ID) is TaskEntityRole.member


async def test_a_rejected_candidate_is_kept_but_not_a_member(
    gateway: FakeGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScrapeLabelUseCase],
) -> None:
    """It was paid for and it is a real album; it just is not this label's."""
    gateway.albums = {ALBUM_ID: make_album(label="Warped Records")}
    offer(gateway, ALBUM_ID)

    report = await make_use_case().execute(LabelRequest(label=LABEL))

    assert report.counters["rejected"] == 1
    assert ALBUM_ID in repository.albums
    assert role_of(repository, ALBUM_ID) is TaskEntityRole.discovered


async def test_exact_refuses_a_different_spelling(
    gateway: FakeGateway, make_use_case: Callable[..., ScrapeLabelUseCase]
) -> None:
    gateway.albums = {ALBUM_ID: make_album(label="Warp Records")}
    offer(gateway, ALBUM_ID)

    report = await make_use_case().execute(LabelRequest(label=LABEL, exact=True))

    assert report.counters["confirmed"] == 0
    assert report.counters["rejected"] == 1


async def test_an_album_with_no_label_is_rejected(
    gateway: FakeGateway, make_use_case: Callable[..., ScrapeLabelUseCase]
) -> None:
    gateway.albums = {ALBUM_ID: make_album(label=None)}
    offer(gateway, ALBUM_ID)

    report = await make_use_case().execute(LabelRequest(label=LABEL))

    assert report.counters["rejected"] == 1


async def test_the_tracks_of_a_confirmed_album_are_stored(
    gateway: FakeGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScrapeLabelUseCase],
) -> None:
    gateway.albums = {ALBUM_ID: make_album(label="Warp")}
    gateway.album_tracks = {ALBUM_ID: [make_track()]}
    offer(gateway, ALBUM_ID)

    await make_use_case().execute(LabelRequest(label=LABEL, fetch_full_tracks=False))

    assert repository.tracks


async def test_the_task_is_targeted_at_the_folded_name(
    gateway: FakeGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScrapeLabelUseCase],
) -> None:
    """So two spellings of one label answer to the same target."""
    gateway.albums = {ALBUM_ID: make_album(label="Warp Records")}
    offer(gateway, ALBUM_ID)

    await make_use_case().execute(LabelRequest(label="WARP RECORDS LTD."))

    assert repository.tasks[0].kind is TaskKind.label
    assert repository.tasks[0].target == "warp"


# --- sizing and stopping ----------------------------------------------------


async def test_a_dry_run_counts_without_fetching(
    gateway: FakeGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScrapeLabelUseCase],
) -> None:
    gateway.albums = {ALBUM_ID: make_album(label="Warp")}
    offer(gateway, ALBUM_ID, GUEST_ID)

    report = await make_use_case().execute(LabelRequest(label=LABEL, dry_run=True))

    assert report.candidates == 2
    assert report.dry_run
    assert gateway.album_batches == []
    assert repository.tasks == []
    assert repository.albums == {}


async def test_truncation_is_carried_into_the_report_and_the_task(
    gateway: FakeGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScrapeLabelUseCase],
) -> None:
    gateway.albums = {ALBUM_ID: make_album(label="Warp")}
    offer(gateway, ALBUM_ID, truncated=True)

    report = await make_use_case().execute(LabelRequest(label=LABEL))

    assert report.truncated
    assert report.status is TaskStatus.succeeded  # no resume would find more
    [task] = repository.tasks
    assert task.attempt_counters["truncated"] == 1
    assert "truncated" not in task.counters  # it does not add up over attempts


async def test_a_budget_stops_between_batches(
    gateway: FakeGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScrapeLabelUseCase],
) -> None:
    gateway.albums = {
        ALBUM_ID: make_album(label="Warp"),
        GUEST_ID: make_album(source_id=sid(GUEST_ID), label="Warp"),
    }
    offer(gateway, ALBUM_ID, GUEST_ID)
    stop = StopController(RunLimits(max_units=1))

    report = await make_use_case(stop, batch_size=1).execute(LabelRequest(label=LABEL))

    assert report.status is TaskStatus.partial
    assert report.stop_reason is StopReason.budget
    # The batch it did reach is committed rather than rolled back with the rest.
    assert set(repository.albums) == {ALBUM_ID}


async def test_an_exhausted_quota_is_partial_not_failed(
    gateway: FakeGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScrapeLabelUseCase],
) -> None:
    offer(gateway, ALBUM_ID)
    gateway.album_failure = make_quota_error()

    report = await make_use_case().execute(LabelRequest(label=LABEL))

    assert report.status is TaskStatus.partial
    assert report.stop_reason is StopReason.quota
    assert repository.tasks[0].status is TaskStatus.partial
    assert repository.limits["me"].resets_at == QUOTA_RESETS_AT


async def test_a_candidate_that_is_gone_leaves_the_run_partial(
    gateway: FakeGateway, make_use_case: Callable[..., ScrapeLabelUseCase]
) -> None:
    gateway.albums = {ALBUM_ID: make_album(label="Warp")}
    offer(gateway, ALBUM_ID, "gone")

    # A budget spent on the last batch has cut nothing short.
    stop = StopController(RunLimits(max_units=1))
    report = await make_use_case(stop).execute(LabelRequest(label=LABEL))

    assert report.attempt_counters["albums_missing"] == 1
    assert (report.status, report.stop_reason) == (TaskStatus.partial, None)


async def test_an_unreadable_candidate_is_tried_again_on_resume(
    gateway: FakeGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScrapeLabelUseCase],
) -> None:
    ids = ["album-0", "album-1", "album-2"]
    gateway.albums = {value: make_album(source_id=sid(value), label="Warp") for value in ids}
    gateway.album_failures = {ids[1]: CatalogUnavailableError("502")}
    offer(gateway, *ids)
    request = LabelRequest(label=LABEL, fetch_full_tracks=False)

    first = await make_use_case().execute(request)

    assert (first.status, first.error) == (TaskStatus.partial, None)
    assert first.attempt_counters["albums_failed"] == 1
    assert (first.counters["confirmed"], first.counters["rejected"]) == (2, 0)

    gateway.album_failures = {}
    gateway.album_batches.clear()
    second = await make_use_case().execute(request, existing_task=repository.tasks[0])

    assert gateway.album_batches == [[ids[1]]]
    assert second.status is TaskStatus.succeeded
    assert second.counters["confirmed"] == 3


async def test_a_short_track_list_leaves_the_run_partial(
    gateway: FakeGateway, make_use_case: Callable[..., ScrapeLabelUseCase]
) -> None:
    gateway.albums = {ALBUM_ID: make_album(label="Warp", tracks_total=1)}
    offer(gateway, ALBUM_ID)

    report = await make_use_case().execute(LabelRequest(label=LABEL, fetch_full_tracks=False))

    assert report.attempt_counters["tracks_missing"] == 1
    assert report.status is TaskStatus.partial


async def test_a_label_with_no_hits_succeeds_quietly(
    make_use_case: Callable[..., ScrapeLabelUseCase],
) -> None:
    report = await make_use_case().execute(LabelRequest(label=LABEL))

    assert report.status is TaskStatus.succeeded
    assert report.candidates == 0


async def test_the_year_filter_reaches_the_search(
    gateway: FakeGateway, make_use_case: Callable[..., ScrapeLabelUseCase]
) -> None:
    await make_use_case().execute(LabelRequest(label=LABEL, years=(1990, 1999)))

    assert gateway.label_searches == [(LABEL, (1990, 1999))]


async def test_a_resumed_label_advances_on_any_budget_and_keeps_its_members(
    gateway: FakeGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScrapeLabelUseCase],
) -> None:
    ids = [f"album-{index}" for index in range(5)]
    gateway.albums = {
        value: make_album(source_id=sid(value), label="Warp" if index % 2 else "Other")
        for index, value in enumerate(ids)
    }
    offer(gateway, *ids)

    def limited() -> StopController:
        stop = StopController(RunLimits(max_units=1))
        stop.note_unit()  # spent before the first batch, as a long search would
        return stop

    report = await make_use_case(limited(), batch_size=2).execute(LabelRequest(label=LABEL))
    attempts = 1
    while report.status is TaskStatus.partial:
        report = await make_use_case(limited(), batch_size=2).execute(
            LabelRequest(label=LABEL), existing_task=repository.tasks[0]
        )
        attempts += 1
        assert attempts < 5

    assert report.status is TaskStatus.succeeded
    assert sorted(value for batch in gateway.album_batches for value in batch) == ids
    assert report.counters["confirmed"] == 2
    roles = {value: role_of(repository, value) for value in ids}
    assert [value for value, role in roles.items() if role is TaskEntityRole.member] == [
        "album-1",
        "album-3",
    ]


async def test_an_album_another_task_stored_is_confirmed_by_its_stored_label(
    gateway: FakeGateway,
    repository: FakeCatalogRepository,
    make_use_case: Callable[..., ScrapeLabelUseCase],
) -> None:
    offer(gateway, ALBUM_ID)
    stop = StopController()
    stop.request(StopReason.interrupted)
    gateway.albums = {ALBUM_ID: make_album(label="Warp")}
    request = LabelRequest(label=LABEL)
    await make_use_case(stop).execute(request)
    await repository.upsert_albums([make_album(label="Warp")])
    await repository.mark_albums_completed([sid(ALBUM_ID)], request.album_profile, NOW)

    report = await make_use_case().execute(request, existing_task=repository.tasks[0])

    assert report.status is TaskStatus.succeeded
    assert gateway.album_batches == []
    assert role_of(repository, ALBUM_ID) is TaskEntityRole.member


# --- progress ----------------------------------------------------------------


async def test_the_total_grows_with_the_candidates(
    gateway: FakeGateway, uow_factory: UnitOfWorkFactory
) -> None:
    gateway.label_hits[LABEL] = [
        SearchPage(source_ids=(sid("a"), sid("b"))),
        SearchPage(source_ids=(sid("c"),)),
    ]
    progress = RecordingProgress()
    use_case = ScrapeLabelUseCase(gateway, uow_factory, batch_size=2, progress=progress)

    await use_case.execute(LabelRequest(label=LABEL))

    assert progress.calls == [("total", 2), ("advance", 2), ("total", 3), ("advance", 1)]


# --- the estimate ------------------------------------------------------------


@pytest.mark.parametrize(
    ("fetch_full_tracks", "expected"),
    # Three search requests (two pages and the empty one), then 40 albums at 0.30 or 0.05.
    [(True, 15), (False, 5)],
)
async def test_a_dry_run_estimates_from_the_pages_walked_and_the_rate_per_album(
    gateway: FakeGateway,
    make_use_case: Callable[..., ScrapeLabelUseCase],
    fetch_full_tracks: bool,
    expected: int,
) -> None:
    gateway.label_hits[LABEL] = [
        SearchPage(source_ids=tuple(sid(f"{page}-{i}") for i in range(20))) for page in range(2)
    ]
    request = LabelRequest(label=LABEL, fetch_full_tracks=fetch_full_tracks, dry_run=True)

    report = await make_use_case().execute(request)

    assert report.estimated_requests == expected


@pytest.mark.parametrize(
    ("fetch_full_tracks", "expected"),
    # Two search requests, then 20 albums one by one, each with about 12 tracks one by one.
    [(True, 2 + 20 * 13), (False, 2 + 20)],
)
async def test_without_batches_every_album_and_track_is_a_request(
    gateway: FakeGateway, uow_factory: UnitOfWorkFactory, fetch_full_tracks: bool, expected: int
) -> None:
    offer(gateway, *(str(i) for i in range(20)))
    use_case = ScrapeLabelUseCase(gateway, uow_factory, rates=ReadRates(batched=False))

    report = await use_case.execute(
        LabelRequest(label=LABEL, fetch_full_tracks=fetch_full_tracks, dry_run=True)
    )

    assert report.estimated_requests == expected


async def test_a_capped_search_has_no_empty_page_to_count(
    gateway: FakeGateway, make_use_case: Callable[..., ScrapeLabelUseCase]
) -> None:
    offer(gateway, ALBUM_ID, truncated=True)

    report = await make_use_case().execute(LabelRequest(label=LABEL, dry_run=True))

    # One search page and a fraction of an album request, rounded up.
    assert report.estimated_requests == 2
