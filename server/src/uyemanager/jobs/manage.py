"""What the user does with jobs and scan settings."""

from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from uyecat.app.dto import (
    ScrapeRequest,
)
from uyecat.domain.models import (
    TaskSource,
)
from uyemanager.jobs.goals import (
    GOALS,
    complete,
    refusal,
)
from uyemanager.jobs.models import (
    EventKind,
    InvalidJobError,
    Job,
    JobEvent,
    JobNotFoundError,
    JobRequest,
    JobStateError,
    JobStep,
    Repeat,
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
    change_settings,
    read_settings,
)
from uyemanager.jobs.transitions import (
    cancel,
    closed,
    events_between,
    go_on,
    pause,
    scheduled,
)


class ManageJobsUseCase:
    """Pausing and cancelling reach a running step at its next safe boundary, through its worker."""

    def __init__(
        self,
        uow_factory: JobUnitOfWorkFactory,
        *,
        defaults: ScrapeRequest,
        allow_undocumented: bool = False,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._uow_factory = uow_factory
        self._defaults = defaults
        self._allow_undocumented = allow_undocumented
        self._clock = clock

    async def create(
        self,
        request: JobRequest,
        *,
        repeat: Repeat | None = None,
        estimated_requests: Mapping[TaskSource, int] | None = None,
    ) -> Job:
        """Queue a job. *estimated_requests* are those of its preview, where it had any."""
        request = complete(request)
        if repeat and not GOALS[request.goal].repeatable:
            raise InvalidJobError("this cannot be repeated")
        for source in request.sources:
            if why := refusal(request.goal, source, allow_undocumented=self._allow_undocumented):
                raise InvalidJobError(why)
        now = self._clock()
        job_id = uuid4()
        async with self._uow_factory() as uow:
            settings = read_settings(await uow.settings.read())
            steps = plan(job_id, request, settings=settings, defaults=self._defaults)
            steps = _priced(steps, estimated_requests or {}, settings)
            anchor = now if repeat else None
            job = Job(job_id, request, steps, now, repeat=repeat, repeat_anchor=anchor)
            job = await uow.jobs.add(job)
            await uow.jobs.add_events([JobEvent(job_id, EventKind.created, now)])
            await uow.commit()
        return job

    async def run_again(self, job_id: UUID) -> Job:
        """Queue the same request once more. A repeat stays where it is."""
        return await self.create((await self.show(job_id)).request)

    async def show(self, job_id: UUID) -> Job:
        async with self._uow_factory() as uow:
            return _found(await uow.jobs.get(job_id), job_id)

    async def queue(self) -> list[Job]:
        async with self._uow_factory() as uow:
            return await uow.jobs.unfinished()

    async def finished(self, *, limit: int = 50, offset: int = 0) -> tuple[list[Job], int]:
        async with self._uow_factory() as uow:
            return await uow.jobs.finished(limit=limit, offset=offset)

    async def repeats(self) -> list[Job]:
        async with self._uow_factory() as uow:
            return await uow.jobs.repeated()

    async def events(
        self, job_id: UUID | None = None, *, after_id: int = 0, limit: int = 200
    ) -> list[JobEvent]:
        async with self._uow_factory() as uow:
            return await uow.jobs.events(job_id, after_id=after_id, limit=limit)

    async def move(self, job_id: UUID, before: UUID | None) -> list[Job]:
        """Put a job before another one, or last. The result is the queue."""
        async with self._uow_factory() as uow:
            queue = await uow.jobs.unfinished(lock=True)
            moved = next((job for job in queue if job.id == job_id), None)
            if moved is None:
                over = _found(await uow.jobs.get(job_id), job_id)
                raise JobStateError(f"the job is over: {over.state}")
            rest = [job for job in queue if job.id != job_id]
            index = len(rest)
            if before is not None and before != job_id:
                ids = [job.id for job in rest]
                if before not in ids:
                    raise JobNotFoundError(f"no job {before} in the queue")
                index = ids.index(before)
            elif before == job_id:
                return queue
            await uow.jobs.place(_positions([*rest[:index], moved], rest[index:]))
            queue = await uow.jobs.unfinished()
            await uow.commit()
        return queue

    async def pause(self, job_id: UUID) -> Job:
        return await self._change(job_id, EventKind.paused, lambda step, _: pause(step))

    async def go_on(self, job_id: UUID) -> Job:
        """Continue a paused job, or take back a request to pause it."""
        return await self._change(job_id, EventKind.continued, go_on)

    async def cancel(self, job_id: UUID) -> Job:
        """End a job for good. A repeat stays: the next run is announced as after any other."""
        return await self._change(job_id, EventKind.cancelled, cancel)

    async def repeat(self, job_id: UUID, repeat: Repeat | None) -> Job:
        """Set or stop the repeat of the series the job belongs to; the result carries it.

        A new interval counts from now, or the next run could be due at once.
        """
        now = self._clock()
        async with self._uow_factory() as uow:
            named = _found(await uow.jobs.get(job_id), job_id)
            if repeat and not GOALS[named.request.goal].repeatable:
                raise InvalidJobError("this cannot be repeated")
            last = await uow.jobs.last_of_series(named.series)
            job = _found(await uow.jobs.get(last or job_id, lock=True), job_id)
            if last and job.repeat is None:
                raise JobStateError("the next run is starting right now; try again")
            if job.repeat is not repeat:
                job = scheduled(replace(job, repeat=repeat, repeat_anchor=now), now)
                await uow.jobs.save(job)
                data = {"repeat": repeat.value if repeat else None}
                await uow.jobs.add_events([JobEvent(job.id, EventKind.repeat_changed, now, data)])
                await uow.commit()
        return job

    async def settings(self) -> ScanSettings:
        async with self._uow_factory() as uow:
            return read_settings(await uow.settings.read())

    async def change_settings(self, changes: Mapping[str, Any]) -> ScanSettings:
        """Set some settings. Workers read them with every step they take."""
        async with self._uow_factory() as uow:
            settings = change_settings(read_settings(await uow.settings.read()), changes)
            await uow.settings.write(settings.model_dump(exclude_defaults=True))
            await uow.jobs.release_ceiling(self._clock())
            await uow.commit()
        return settings

    async def _change(
        self, job_id: UUID, kind: EventKind, change: Callable[[JobStep, datetime], JobStep]
    ) -> Job:
        now = self._clock()
        async with self._uow_factory() as uow:
            job = await self._unfinished(uow, job_id)
            after = replace(job, steps=tuple(change(step, now) for step in job.steps))
            after = closed(after, now)
            if after != job:
                await uow.jobs.save(after)
                events = [JobEvent(job_id, kind, now), *events_between(job, after, now)]
                await uow.jobs.add_events(events)
                await uow.commit()
        return after

    @staticmethod
    async def _unfinished(uow: JobUnitOfWork, job_id: UUID) -> Job:
        job = _found(await uow.jobs.get(job_id, lock=True), job_id)
        if job.state.over:
            raise JobStateError(f"the job is over: {job.state}")
        return job


def _found(job: Job | None, job_id: UUID) -> Job:
    if job is None:
        raise JobNotFoundError(f"no job with id {job_id}")
    return job


def _positions(placed: list[Job], after: list[Job]) -> dict[UUID, int]:
    """Renumber the jobs up to the moved one, to keep them in this order before the others.

    New jobs get zero, so the numbers go down from there: what the user has put first stays
    first, whatever is queued later.
    """
    if after:
        first = after[0].position - len(placed)
        return {job.id: first + index for index, job in enumerate(placed)}
    last = max((job.position for job in placed), default=0)
    return {placed[-1].id: last + 1}


def _priced(
    steps: tuple[JobStep, ...], estimates: Mapping[TaskSource, int], settings: ScanSettings
) -> tuple[JobStep, ...]:
    """Note the price of a source on its last step: the scan before a deepening is cheap."""
    last = {step.source: step.sequence for step in steps}
    return tuple(
        replace(
            step,
            estimated_requests=estimates[step.source],
            large=step.large or estimates[step.source] > settings.large_job_requests,
        )
        if step.source in estimates and step.sequence == last[step.source]
        else step
        for step in steps
    )
