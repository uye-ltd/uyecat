"""An in-memory job queue. One unit of work at a time; what is not committed is dropped."""

from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from types import TracebackType
from typing import Any, Self, cast
from uuid import UUID, uuid4

from uyecat.app.dto import (
    ScrapeRequest,
)
from uyecat.domain.models import (
    ScrapeTask,
    TaskListFilter,
    TaskSource,
)
from uyemanager.domain.catalog import (
    BuildState,
)
from uyemanager.domain.catalog_ports import (
    CatalogUnitOfWorkFactory,
)
from uyemanager.jobs.builds import (
    BuildRecord,
)
from uyemanager.jobs.models import (
    Goal,
    Job,
    JobEvent,
    JobRequest,
    JobState,
    JobStep,
    LeaseLostError,
    StopRequest,
    Subject,
    WaitReason,
)
from uyemanager.jobs.notices import (
    EXPIRES_AFTER,
    Notice,
    OutboxState,
    OutgoingMessage,
    wanted,
)
from uyemanager.jobs.reparse import (
    ReparseRecord,
)
from uyemanager.jobs.settings import (
    read_settings,
)

NOW = datetime(2026, 3, 1, 12, 30, tzinfo=UTC)
DEFAULTS = ScrapeRequest(reference="", market="DE")
SPOTIFY, DISCOGS, BANDCAMP = TaskSource.spotify, TaskSource.discogs, TaskSource.bandcamp


@dataclass
class Clock:
    now: datetime = NOW

    def __call__(self) -> datetime:
        return self.now

    def pass_(self, **delta: float) -> None:
        self.now += timedelta(**delta)


@dataclass
class Queued:
    notice: Notice
    id: UUID
    next_at: datetime
    attempts: int = 0
    sent_at: datetime | None = None
    dropped_at: datetime | None = None
    error: str | None = None
    error_at: datetime | None = None

    @property
    def pending(self) -> bool:
        return self.sent_at is None and self.dropped_at is None


class FakeNotices:
    def __init__(self, state: State) -> None:
        self._state = state

    async def add(self, notice: Notice) -> None:
        if wanted(notice.kind, read_settings(self._state.settings)):
            queued = Queued(notice, uuid4(), notice.at)
            self._state.notices.setdefault(notice.key, queued)

    async def expire(self, now: datetime) -> None:
        for queued in self._state.notices.values():
            if queued.pending and queued.notice.at + EXPIRES_AFTER <= now:
                queued.dropped_at = now

    async def claim(self, now: datetime, *, until: datetime) -> OutgoingMessage | None:
        due = [q for q in self._state.notices.values() if q.pending and q.next_at <= now]
        if not due:
            return None
        queued = min(due, key=lambda q: q.next_at)
        queued.attempts, queued.next_at = queued.attempts + 1, until
        notice = queued.notice
        return OutgoingMessage(
            queued.id, notice.title, notice.body, notice.path, notice.silent, queued.attempts
        )

    async def delivered(self, message: OutgoingMessage, now: datetime) -> None:
        self._queued(message).sent_at = now

    async def drop(self, message: OutgoingMessage, now: datetime, error: str) -> None:
        queued = self._queued(message)
        queued.dropped_at, queued.error, queued.error_at = now, error, now

    async def postpone(
        self, message: OutgoingMessage, now: datetime, *, until: datetime, error: str
    ) -> None:
        queued = self._queued(message)
        queued.next_at, queued.error, queued.error_at = until, error, now

    async def state(self) -> OutboxState:
        rows = self._state.notices.values()
        last_sent = max((q.sent_at for q in rows if q.sent_at), default=None)
        failed = max((q for q in rows if q.error_at), key=lambda q: q.error_at or NOW, default=None)
        if failed and last_sent and failed.error_at and failed.error_at <= last_sent:
            failed = None
        return OutboxState(
            sum(q.pending for q in rows),
            last_sent,
            failed.error if failed else None,
            failed.error_at if failed else None,
        )

    def _queued(self, message: OutgoingMessage) -> Queued:
        return next(q for q in self._state.notices.values() if q.id == message.id)


@dataclass
class State:
    jobs: dict[UUID, Job] = field(default_factory=dict)
    events: list[JobEvent] = field(default_factory=list)
    settings: dict[str, Any] = field(default_factory=dict)
    usage: dict[tuple[TaskSource, datetime, bool], int] = field(default_factory=dict)
    hidden: set[tuple[TaskSource, str]] = field(default_factory=set)
    tasks: dict[UUID, ScrapeTask] = field(default_factory=dict)
    build: BuildRecord = field(default_factory=BuildRecord)
    reparse: ReparseRecord = field(default_factory=ReparseRecord)
    last_id: int = 0
    # The outbox, by the key of the event.
    notices: dict[str, Queued] = field(default_factory=dict)
    # Jobs whose tasks brought a release nobody had seen.
    brought_new: set[UUID] = field(default_factory=set)


class FakeTasks:
    def __init__(self, state: State) -> None:
        self._tasks = state.tasks

    async def save_task(self, task: ScrapeTask) -> None:
        self._tasks[task.id] = deepcopy(task)

    async def get_task(self, task_id: UUID) -> ScrapeTask | None:
        return deepcopy(self._tasks.get(task_id))

    async def recent_tasks(self, limit: int) -> list[ScrapeTask]:
        return list(self._tasks.values())[:limit]

    async def child_tasks(self, task_id: UUID) -> list[ScrapeTask]:  # noqa: ARG002
        return []

    async def list_tasks(
        self, filters: TaskListFilter, *, limit: int, offset: int
    ) -> tuple[list[ScrapeTask], int]:
        raise NotImplementedError


class FakeSettings:
    def __init__(self, state: State) -> None:
        self._state = state

    async def read(self) -> dict[str, Any]:
        return dict(self._state.settings)

    async def write(self, values: Mapping[str, Any]) -> None:
        self._state.settings = dict(values)


class FakeBuilds:
    def __init__(self, state: State) -> None:
        self._state = state

    async def read(self, *, lock: bool = False) -> BuildRecord:  # noqa: ARG002
        return self._state.build

    async def save(self, record: BuildRecord) -> None:
        self._state.build = record


class FakeReparse:
    def __init__(self, state: State) -> None:
        self._state = state

    async def read(self, *, lock: bool = False) -> ReparseRecord:  # noqa: ARG002
        return self._state.reparse

    async def save(self, record: ReparseRecord) -> None:
        self._state.reparse = record


class FakeHidden:
    def __init__(self, state: State) -> None:
        self._state = state

    async def sources(
        self, goal: Goal, subjects: Mapping[TaskSource, Subject]
    ) -> frozenset[TaskSource]:
        return frozenset(
            source
            for source, subject in subjects.items()
            if goal is not Goal.own_playlists and (source, subject.key) in self._state.hidden
        )


class FakeUsage:
    def __init__(self, state: State) -> None:
        self._usage = state.usage

    async def add(self, source: TaskSource, hour: datetime, *, large: bool, requests: int) -> None:
        key = (source, hour, large)
        self._usage[key] = self._usage.get(key, 0) + requests

    async def totals(self, since: datetime) -> dict[tuple[TaskSource, bool], int]:
        totals: dict[tuple[TaskSource, bool], int] = {}
        for (source, hour, large), requests in self._usage.items():
            if hour >= since:
                totals[source, large] = totals.get((source, large), 0) + requests
        return totals

    async def by_hour(
        self, source: TaskSource, since: datetime, *, large: bool | None = None
    ) -> dict[datetime, int]:
        hours: dict[datetime, int] = {}
        for (asked, hour, was_large), requests in self._usage.items():
            if asked is source and hour >= since and large in {None, was_large}:
                hours[hour] = hours.get(hour, 0) + requests
        return hours


class FakeJobs:
    def __init__(self, state: State) -> None:
        self._state = state

    def _id(self) -> int:
        self._state.last_id += 1
        return self._state.last_id

    def _steps(self) -> list[JobStep]:
        return [step for job in self._state.jobs.values() for step in job.steps]

    async def add(self, job: Job) -> Job:
        job = replace(job, steps=tuple(replace(step, id=self._id()) for step in job.steps))
        self._state.jobs[job.id] = job
        return job

    async def get(self, job_id: UUID, *, lock: bool = False) -> Job | None:  # noqa: ARG002
        return self._state.jobs.get(job_id)

    async def save(self, job: Job) -> None:
        self._state.jobs[job.id] = job

    async def unfinished(self, *, lock: bool = False) -> list[Job]:  # noqa: ARG002
        jobs = [job for job in self._state.jobs.values() if job.finished_at is None]
        return sorted(jobs, key=lambda job: job.queue_key)

    async def finished(self, *, limit: int, offset: int) -> tuple[list[Job], int]:
        over = [(job.finished_at, job) for job in self._state.jobs.values() if job.finished_at]
        jobs = [job for _, job in sorted(over, key=lambda pair: pair[0], reverse=True)]
        return jobs[offset : offset + limit], len(jobs)

    async def failed(self, since: datetime, *, limit: int) -> list[Job]:
        jobs = [
            job
            for job in self._state.jobs.values()
            if job.finished_at
            and job.finished_at >= since
            and any(step.state is JobState.failed for step in job.steps)
            and all(step.state is not JobState.cancelled for step in job.steps)
        ]
        return sorted(jobs, key=lambda job: job.finished_at or since, reverse=True)[:limit]

    async def repeated(self) -> list[Job]:
        return [job for job in self._state.jobs.values() if job.repeat]

    async def last_of_series(self, series: UUID) -> UUID | None:
        jobs = [job for job in self._state.jobs.values() if job.series == series and job.repeat]
        assert len(jobs) <= 1
        return jobs[0].id if jobs else None

    async def place(self, positions: Mapping[UUID, int]) -> None:
        for job_id, position in positions.items():
            self._state.jobs[job_id] = replace(self._state.jobs[job_id], position=position)

    async def lock_due_repeat(self, now: datetime) -> Job | None:
        jobs = self._state.jobs.values()
        return next((job for job in jobs if job.next_run_at and job.next_run_at <= now), None)

    async def lock_next_step(self, source: TaskSource, now: datetime) -> JobStep | None:
        ready = []
        for job in self._state.jobs.values():
            steps = [step for step in job.steps if step.source is source and not step.state.over]
            if any(step.state is JobState.running for step in steps):
                return None
            front = min(steps, key=lambda step: step.sequence, default=None)
            if front and (
                front.state is JobState.queued
                or (
                    front.state is JobState.waiting and front.not_before and front.not_before <= now
                )
            ):
                ready.append(((job.position, front.large, job.created_at, job.id), front))
        return min(ready, key=lambda pair: pair[0])[1] if ready else None

    async def has_work(self, now: datetime) -> bool:
        running = any(step.state is JobState.running for step in self._steps())
        sources = {step.source for step in self._steps()}
        return running or any([await self.lock_next_step(source, now) for source in sources])

    async def save_step(self, step: JobStep) -> None:
        job = self._state.jobs[step.job_id]
        steps = tuple(step if old.id == step.id else old for old in job.steps)
        self._state.jobs[job.id] = replace(job, steps=steps)

    async def touch(
        self, step: JobStep, now: datetime, *, done: int, total: int | None, requests: int
    ) -> StopRequest | None:
        held = next((s for s in self._steps() if s.id == step.id), None)
        if held is None or held.lease_owner != step.lease_owner:
            raise LeaseLostError("the step was taken back")
        spent = held.requests + requests
        await self.save_step(
            replace(held, heartbeat_at=now, done=done, total=total, requests=spent)
        )
        return held.stop_request

    async def abandoned(self, before: datetime) -> list[JobStep]:
        return [s for s in self._steps() if s.heartbeat_at and s.heartbeat_at < before]

    async def release_ceiling(self, now: datetime) -> None:
        for step in self._steps():
            if step.wait_reason is WaitReason.daily_ceiling:
                await self.save_step(replace(step, not_before=now))

    async def found_new(self, job_id: UUID, since: datetime) -> bool:  # noqa: ARG002
        return job_id in self._state.brought_new

    async def add_events(self, events: Sequence[JobEvent]) -> None:
        self._state.events += [replace(event, id=self._id()) for event in events]

    async def events(self, job_id: UUID | None, *, after_id: int, limit: int) -> list[JobEvent]:
        found = [
            event
            for event in self._state.events
            if job_id in {None, event.job_id} and cast("int", event.id) > after_id
        ]
        return found[:limit]


class FakeJobDatabase:
    """Call it for a unit of work."""

    def __init__(self) -> None:
        self.state = State()

    def __call__(self) -> FakeJobUnitOfWork:
        return FakeJobUnitOfWork(self)


class FakeJobUnitOfWork:
    jobs: FakeJobs
    settings: FakeSettings
    usage: FakeUsage
    builds: FakeBuilds
    reparse: FakeReparse
    hidden: FakeHidden
    notices: FakeNotices
    tasks: FakeTasks

    def __init__(self, database: FakeJobDatabase) -> None:
        self._database = database

    async def __aenter__(self) -> Self:
        self._begin()
        return self

    def _begin(self) -> None:
        self._state = deepcopy(self._database.state)
        self.jobs = FakeJobs(self._state)
        self.settings = FakeSettings(self._state)
        self.usage = FakeUsage(self._state)
        self.builds = FakeBuilds(self._state)
        self.reparse = FakeReparse(self._state)
        self.hidden = FakeHidden(self._state)
        self.notices = FakeNotices(self._state)
        self.tasks = FakeTasks(self._state)

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        pass

    async def commit(self) -> None:
        self._database.state = self._state
        self._begin()


class FakeCatalogState:
    """Of the catalog only what is asked of it here: whether a build is due."""

    def __init__(self) -> None:
        self.now = BuildState()
        # Set by who reads or makes match decisions.
        self.decisions: object = None

    @property
    def uows(self) -> CatalogUnitOfWorkFactory:
        return cast("CatalogUnitOfWorkFactory", lambda: self)

    @property
    def catalog(self) -> Self:
        return self

    async def state(self) -> BuildState:
        return self.now

    async def commit(self) -> None:
        pass

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        pass


def artist_job(*sources: TaskSource, name: str = "Burial") -> JobRequest:
    """Ask for all releases of an artist, in Discogs unless told otherwise."""
    sources = sources or (DISCOGS,)
    keys = {SPOTIFY: "0" * 22, DISCOGS: "42", BANDCAMP: "https://burial.bandcamp.com"}
    subjects = {source: Subject(keys[source], name) for source in sources}
    return JobRequest(Goal.artist_releases, sources, name, subjects)
