"""Commit task accounting together with its catalog writes."""

from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime

import structlog

from spotify_scraper.domain.models import ScrapeTask, TaskStatus
from spotify_scraper.domain.ports import UnitOfWork, UnitOfWorkFactory


def is_record_count(key: str) -> bool:
    return not key.endswith("_missing") and key not in {
        "releases_found",
        "playlists_skipped",
        "failed",
        "partial",
        "succeeded",
    }


async def commit_progress(uow: UnitOfWork, task: ScrapeTask, attempt: Mapping[str, int]) -> None:
    accumulated = dict(task.counters)
    for key, value in attempt.items():
        if is_record_count(key):
            accumulated[key] = accumulated.get(key, 0) + value - task.attempt_counters.get(key, 0)
    staged = replace(task, counters=accumulated, attempt_counters=dict(attempt))
    await uow.tasks.save_task(staged)
    await uow.commit()
    task.counters = accumulated
    task.attempt_counters = dict(attempt)


def reopen(task: ScrapeTask) -> None:
    task.status = TaskStatus.running
    task.finished_at = None
    task.error = None
    task.attempt_counters = {}


def finish(task: ScrapeTask, status: TaskStatus, now: datetime, error: str | None = None) -> None:
    task.status = status
    task.finished_at = now
    task.error = error


@asynccontextmanager
async def guard_task(
    factory: UnitOfWorkFactory,
    task: ScrapeTask,
    clock: Callable[[], datetime],
    *,
    enabled: bool = True,
) -> AsyncIterator[None]:
    """Close unexpected failures without replacing the original exception."""
    try:
        yield
    except Exception as exc:
        if enabled and task.status is TaskStatus.running:
            finish(task, TaskStatus.failed, clock(), str(exc))
            try:
                async with factory(task.id) as uow:
                    await uow.tasks.save_task(task)
                    await uow.commit()
            except Exception:  # noqa: BLE001 - preserve the primary failure if bookkeeping fails
                structlog.get_logger(__name__).exception(
                    "could not close failed task", task_id=str(task.id)
                )
        raise
