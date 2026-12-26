"""The side of the queue a worker sees: take a step, report on it, hand it back.

Every call is one short transaction, so it goes through a pooler that shares connections between
transactions. A lease is a row with a time on it, not a lock: a worker that dies leaves it behind,
and ``recover`` takes it back.
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Final
from uuid import uuid4

import structlog

from uyecat.app.dto import (
    ScrapeRequest,
)
from uyecat.app.tasks import (
    finish,
)
from uyecat.domain.models import (
    ScrapeTask,
    TaskSource,
    TaskStatus,
)
from uyemanager.jobs.errors import (
    WORKER_LOST,
)
from uyemanager.jobs.models import (
    EventKind,
    Job,
    JobEvent,
    JobState,
    JobStep,
    LeaseLostError,
    SourceBusyError,
    StopRequest,
)
from uyemanager.jobs.notices import (
    job_finished,
    step_failed,
)
from uyemanager.jobs.planner import (
    plan,
)
from uyemanager.jobs.ports import (
    JobUnitOfWork,
    JobUnitOfWorkFactory,
)
from uyemanager.jobs.settings import (
    ScanSettings,
    read_settings,
)
from uyemanager.jobs.transitions import (
    Outcome,
    Result,
    claim,
    events_between,
    hold,
    scheduled,
    settle,
    with_step,
)
from uyemanager.jobs.usage import (
    allowance,
    hour_of,
    window_start,
)

log = structlog.get_logger(__name__)

# A worker reports several times within this; one that has not is taken for dead.
LEASE: Final = timedelta(minutes=2)


@dataclass(frozen=True, slots=True)
class Lease:
    """A step to run now: resume its task, and stop after so many requests."""

    step: JobStep
    task: ScrapeTask
    max_requests: int


class WorkQueue:
    def __init__(
        self,
        uow_factory: JobUnitOfWorkFactory,
        worker: str,
        *,
        defaults: ScrapeRequest,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._uow_factory = uow_factory
        self._worker = worker
        self._defaults = defaults
        self._clock = clock

    async def claim(self, source: TaskSource) -> Lease | None:
        """Take the next step of a source, or nothing if none may run now.

        Its task is stored first, so that a run cut off at any point is resumed, not started over.
        """
        now = self._clock()
        async with self._uow_factory() as uow:
            settings = read_settings(await uow.settings.read())
            step = await self._next_affordable(uow, source, settings, now)
            if step is None:
                await uow.commit()
                return None
            started = claim(step, f"{self._worker}/{uuid4().hex[:12]}", now)
            task = await uow.tasks.get_task(step.task_id) if step.task_id else None
            if task is None:
                task = _task_of(step, now)
                await uow.tasks.save_task(task)
                started = replace(started, task_id=task.id)
            try:
                await uow.jobs.save_step(started)
            except SourceBusyError:
                return None
            if step.started_at is None:
                data = {"source": step.source.value, "kind": step.kind.value}
                event = JobEvent(step.job_id, EventKind.step_started, now, data)
                await uow.jobs.add_events([event])
            await uow.commit()
        return Lease(started, task, settings.slice_requests)

    async def _next_affordable(
        self, uow: JobUnitOfWork, source: TaskSource, settings: ScanSettings, now: datetime
    ) -> JobStep | None:
        """Pass over large steps the daily ceiling forbids, and say on each until when."""
        spent = await uow.usage.by_hour(source, window_start(now), large=True)
        ceiling = settings.daily_ceiling(source)
        budget = allowance(ceiling, spent, now, needed=settings.slice_requests)
        while step := await uow.jobs.lock_next_step(source, now):
            if not step.large or budget.frees_at is None:
                return step
            held = hold(step, budget.frees_at)
            await uow.jobs.save_step(held)
            data = {
                "source": source.value,
                "kind": step.kind.value,
                "reason": held.wait_reason,
                "until": budget.frees_at.isoformat(),
            }
            await uow.jobs.add_events([JobEvent(step.job_id, EventKind.step_waiting, now, data)])
        return None

    async def heartbeat(
        self, lease: Lease, *, done: int, total: int | None, requests: int
    ) -> StopRequest | None:
        """Keep the lease, note the progress, and return whether to pause or cancel.

        *requests* are those sent since the last report. On ``LeaseLostError`` stop at once and
        do not settle: somebody else has the step.
        """
        now = self._clock()
        async with self._uow_factory() as uow:
            asked = await uow.jobs.touch(lease.step, now, done=done, total=total, requests=requests)
            await self._note_usage(uow, lease.step, requests, now)
            await uow.commit()
        return asked

    async def settle(
        self,
        lease: Lease,
        outcome: Outcome,
        *,
        done: int,
        total: int | None,
        requests: int,
    ) -> Job:
        """End the slice. *requests* are those sent since the last heartbeat."""
        now = self._clock()
        async with self._uow_factory() as uow:
            job = await uow.jobs.get(lease.step.job_id, lock=True)
            step = _held(job, lease.step)
            if job is None or step is None:
                raise LeaseLostError("the step was taken back")
            step = replace(step, done=done, total=total, requests=step.requests + requests)
            await self._note_usage(uow, step, requests, now)
            after = await self._settled(uow, job, step, outcome, now)
            await uow.commit()
        return after

    async def recover(self) -> int:
        """Take back the steps of workers that died, and return how many."""
        now = self._clock()
        async with self._uow_factory() as uow:
            lost = await uow.jobs.abandoned(now - LEASE)
        taken = 0
        for step in lost:
            async with self._uow_factory() as uow:
                job = await uow.jobs.get(step.job_id, lock=True)
                current = _held(job, step)
                if job is None or current is None or current.heartbeat_at != step.heartbeat_at:
                    continue
                task = await uow.tasks.get_task(step.task_id) if step.task_id else None
                await self._settled(uow, job, current, _outcome_of(task), now)
                await uow.commit()
            log.warning("step taken back from a lost worker", step=step.id, job=str(step.job_id))
            taken += 1
        return taken

    async def start_due(self) -> list[Job]:
        """Start the jobs whose next run is due, once each however many runs were missed."""
        started: list[Job] = []
        while (found := await self._start_one()) is not None:
            started += found
        return started

    async def _start_one(self) -> tuple[Job, ...] | None:
        """Start the next due repeat; ``None`` when no more is due.

        A repeat passes over the sources whose artist or label is hidden. With all of them
        hidden there is no run, and the repeat waits for its next date.
        """
        now = self._clock()
        async with self._uow_factory() as uow:
            last = await uow.jobs.lock_due_repeat(now)
            if last is None:
                return None
            request = last.request
            hidden = await uow.hidden.sources(request.goal, request.subjects)
            shown = tuple(source for source in request.sources if source not in hidden)
            skipped = [source.value for source in request.sources if source in hidden]
            if not shown:
                await uow.jobs.save(scheduled(last, now))
                event = JobEvent(last.id, EventKind.skipped_hidden, now, {"sources": skipped})
                await uow.jobs.add_events([event])
                await uow.commit()
                return ()
            job_id = uuid4()
            settings = read_settings(await uow.settings.read())
            steps = plan(
                job_id,
                replace(request, sources=shown),
                settings=settings,
                defaults=self._defaults,
                repeated=True,
            )
            job = Job(
                job_id,
                last.request,
                steps,
                created_at=now,
                repeat=last.repeat,
                repeat_anchor=last.repeat_anchor,
                repeat_of=last.series,
            )
            await uow.jobs.save(replace(last, repeat=None, repeat_anchor=None, next_run_at=None))
            job = await uow.jobs.add(job)
            data = {"repeat_of": str(last.series)}
            events = [JobEvent(job_id, EventKind.created, now, data)]
            if skipped:
                events.append(JobEvent(job_id, EventKind.skipped_hidden, now, {"sources": skipped}))
            await uow.jobs.add_events(events)
            await uow.commit()
        return (job,)

    async def _settled(
        self, uow: JobUnitOfWork, job: Job, step: JobStep, outcome: Outcome, now: datetime
    ) -> Job:
        settings = read_settings(await uow.settings.read())
        step = replace(step, large=step.large or step.requests > settings.large_job_requests)
        if step.task_id and (task := await uow.tasks.get_task(step.task_id)):
            step = replace(step, counters=task.counters)
            if task.status is TaskStatus.running:
                # The run broke before the use case could close its task.
                failed = outcome.result in {Result.failed, Result.retry}
                status = TaskStatus.failed if failed else TaskStatus.partial
                finish(task, status, now, outcome.error)
                await uow.tasks.save_task(task)
        changed = settle(step, outcome, now)
        after = with_step(job, changed, now)
        await uow.jobs.save(after)
        await uow.jobs.add_events(events_between(job, after, now))
        await self._tell(uow, job, after, changed, settings=settings, now=now)
        return after

    @staticmethod
    async def _tell(
        uow: JobUnitOfWork,
        before: Job,
        after: Job,
        changed: JobStep,
        *,
        settings: ScanSettings,
        now: datetime,
    ) -> None:
        """Put into the outbox what the user is to hear of this end of a slice."""
        if notice := step_failed(after, changed, now):
            await uow.notices.add(notice)
        if before.finished_at or not after.finished_at:
            return
        notice = job_finished(after, settings, now)
        # A repeat that brought nothing is not worth a word.
        if notice and (
            after.repeat_of is None or await uow.jobs.found_new(after.id, after.created_at)
        ):
            await uow.notices.add(notice)

    @staticmethod
    async def _note_usage(uow: JobUnitOfWork, step: JobStep, requests: int, now: datetime) -> None:
        if requests:
            await uow.usage.add(step.source, hour_of(now), large=step.large, requests=requests)


def _held(job: Job | None, leased: JobStep) -> JobStep | None:
    """Return the step as it is now, unless its lease is not the one given."""
    steps = job.steps if job else ()
    step = next((step for step in steps if step.id == leased.id), None)
    if step is None or step.state is not JobState.running:
        return None
    return step if step.lease_owner == leased.lease_owner else None


def _task_of(step: JobStep, now: datetime) -> ScrapeTask:
    return ScrapeTask(
        id=uuid4(),
        source=step.source,
        kind=step.kind,
        status=TaskStatus.running,
        started_at=now,
        target=step.target,
        params=dict(step.params),
    )


def _outcome_of(task: ScrapeTask | None) -> Outcome:
    """Read from its task how the last slice of a dead worker went."""
    if task is None or task.status is TaskStatus.running:
        return Outcome(Result.retry, WORKER_LOST)
    if task.status is TaskStatus.succeeded:
        return Outcome(Result.succeeded)
    if task.status is TaskStatus.failed:
        return Outcome(Result.retry, task.error)
    return Outcome(Result.unfinished)
