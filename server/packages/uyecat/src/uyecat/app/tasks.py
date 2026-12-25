"""Commit task accounting together with the writes it describes, for every source."""

from collections import Counter
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime

import structlog

from uyecat.app.stop import (
    StopController,
)
from uyecat.domain.errors import (
    ScraperError,
)
from uyecat.domain.models import (
    ScrapeTask,
    TaskStatus,
)
from uyecat.domain.ports import (
    ProgressReporter,
    TaskUnitOfWork,
    TaskUnitOfWorkFactory,
)

REQUESTS = "requests"
# Counted when `--force` has restarted the listing, so that resuming the task does not again.
RESTARTED = "listing_restarted"
# Counted when `--refresh` has re-opened a listing, so resuming does not walk it again.
REFRESHED = "listing_refreshed"
# The task param that lets a Spotify walk pass over albums stored before the task began.
FRESH_SINCE = "fresh_since"


def is_record_count(key: str) -> bool:
    """Whether attempts add up to a total. The rest describes one attempt only."""
    return not key.endswith(("_missing", "_failed", "_skipped")) and key not in {
        "releases_found",
        "failed",
        "partial",
        "succeeded",
        "truncated",
    }


async def commit_progress(
    uow: TaskUnitOfWork, task: ScrapeTask, attempt: Mapping[str, int]
) -> None:
    accumulated = dict(task.counters)
    for key, value in attempt.items():
        if is_record_count(key):
            accumulated[key] = accumulated.get(key, 0) + value - task.attempt_counters.get(key, 0)
    staged = replace(task, counters=accumulated, attempt_counters=dict(attempt))
    await uow.tasks.save_task(staged)
    await uow.commit()
    task.counters = accumulated
    task.attempt_counters = dict(attempt)


def fresh_since(task: ScrapeTask) -> datetime:
    """Albums stored in full since then are not fetched again when *task* goes on.

    Those it has stored itself, and with the param also older ones.
    """
    stored = task.params.get(FRESH_SINCE)
    if stored is None:
        return task.started_at
    return min(task.started_at, datetime.fromisoformat(stored))


def reopen(task: ScrapeTask) -> None:
    task.status = TaskStatus.running
    task.finished_at = None
    task.error = None
    task.attempt_counters = {}


def finish(task: ScrapeTask, status: TaskStatus, now: datetime, error: str | None = None) -> None:
    task.status = status
    task.finished_at = now
    task.error = error


def describe_safely(exc: Exception) -> str:
    """Name an unexpected error without quoting it.

    Its text may hold the parameters of an SQL statement, and so stored Discogs content, which
    must not be shown; ``task show`` shows errors. Our own errors are written to be read.
    """
    return str(exc) if isinstance(exc, ScraperError) else f"unexpected {type(exc).__name__}"


class TaskRun:
    """One attempt at a task whose counters are written in steps.

    ``counters`` is the working copy. What is reported and stored comes from the task, which
    only ever holds what was committed, so a step that was rolled back is not counted.
    """

    def __init__(
        self,
        factory: TaskUnitOfWorkFactory,
        task: ScrapeTask,
        stop: StopController,
        clock: Callable[[], datetime],
    ) -> None:
        self.task = task
        self.counters: Counter[str] = Counter()
        self._factory = factory
        self._stop = stop
        self._clock = clock
        self._spent_before = stop.requests

    @property
    def requests(self) -> int:
        """Requests this attempt has spent."""
        return self._stop.requests - self._spent_before

    async def start(self) -> None:
        async with self._factory() as uow:
            await uow.tasks.save_task(self.task)
            await uow.commit()

    async def commit(self, uow: TaskUnitOfWork) -> None:
        """Commit *uow* together with the counters."""
        await commit_progress(uow, self.task, {**self.counters, REQUESTS: self.requests})

    async def close(self, status: TaskStatus, error: str | None = None) -> None:
        finish(self.task, status, self._clock(), error)
        async with self._factory() as uow:
            committed = {**self.task.attempt_counters, REQUESTS: self.requests}
            await commit_progress(uow, self.task, committed)


def report_fetching(progress: ProgressReporter, task: ScrapeTask, due: int) -> int:
    """Say how many releases *task* is to fetch, *due* and those it has fetched already.

    A reporter starts from zero at every attempt, so what earlier ones did is reported again.
    Returns the total.
    """
    done = task.counters.get("releases_fetched", 0) + task.counters.get("releases_gone", 0)
    progress.set_total(done + due)
    if done:
        progress.advance(done)
    return done + due


def without_requests(counters: Mapping[str, int]) -> dict[str, int]:
    """Counters for a report that shows the requests of the run on a line of their own."""
    return {key: value for key, value in counters.items() if key != REQUESTS}


@asynccontextmanager
async def guard_task(
    factory: TaskUnitOfWorkFactory,
    task: ScrapeTask,
    clock: Callable[[], datetime],
    *,
    enabled: bool = True,
    describe: Callable[[Exception], str] = str,
    status_of: Callable[[Exception], TaskStatus] = lambda _: TaskStatus.failed,
) -> AsyncIterator[None]:
    """Close a task whose run raised, without replacing the original exception."""
    try:
        yield
    except Exception as exc:
        if enabled and task.status is TaskStatus.running:
            finish(task, status_of(exc), clock(), describe(exc))
            try:
                async with factory() as uow:
                    await uow.tasks.save_task(task)
                    await uow.commit()
            except Exception:  # noqa: BLE001 - preserve the primary failure if bookkeeping fails
                structlog.get_logger(__name__).exception(
                    "could not close failed task", task_id=str(task.id)
                )
        raise
