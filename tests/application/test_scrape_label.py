"""Scraping a label: which candidates are confirmed, and what happens to the rest."""

from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID

import pytest

from spotify_scraper.application.scrape_label import LabelRequest, ScrapeLabelUseCase
from spotify_scraper.application.stop import RunLimits, StopController, StopReason
from spotify_scraper.domain.models import (
    EntityType,
    SearchPage,
    TaskEntityRole,
    TaskKind,
    TaskStatus,
)
from spotify_scraper.domain.ports import UnitOfWork, UnitOfWorkFactory
from tests.application.fakes import FakeCatalogRepository, FakeGateway, FakeUnitOfWork
from tests.db.factories import (
    ALBUM_ID,
    GUEST_ID,
    QUOTA_RESETS_AT,
    make_album,
    make_quota_error,
    make_track,
    sid,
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


async def test_truncation_is_carried_into_the_report(
    gateway: FakeGateway, make_use_case: Callable[..., ScrapeLabelUseCase]
) -> None:
    gateway.albums = {ALBUM_ID: make_album(label="Warp")}
    offer(gateway, ALBUM_ID, truncated=True)

    report = await make_use_case().execute(LabelRequest(label=LABEL))

    assert report.truncated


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
