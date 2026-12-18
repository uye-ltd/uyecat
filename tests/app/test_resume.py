"""Stored parameter decoding is application logic independent of the CLI."""

from typing import Any

import pytest

from spotify_scraper.app.dto import ScrapeRequest
from spotify_scraper.app.resume import ResumeSpec, TaskResumeError, prepare_resume
from spotify_scraper.domain.models import TaskKind, TaskStatus
from tests.app.fakes import FakeCatalogRepository, FakeUnitOfWork
from tests.db.factories import make_task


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
