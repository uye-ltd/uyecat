"""Stored parameter decoding is application logic independent of the CLI."""

from typing import Any

import pytest

from tests.app.fakes import FakeCatalogRepository, FakeUnitOfWork
from tests.db.factories import make_task
from uyecat.app.dto import ScrapeRequest
from uyecat.app.resume import (
    BandcampResumeSpec,
    ResumeSpec,
    TaskResumeError,
    prepare_resume,
)
from uyecat.app.scrape_bandcamp import (
    BandcampAccountRequest,
    BandcampArtistRequest,
    BandcampLabelRequest,
    BandcampReleaseRequest,
)
from uyecat.domain.models import TaskKind, TaskSource, TaskStatus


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
