from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Annotated, Any, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from uyecat.domain.models import (
    TaskKind,
    TaskSource,
)
from uyemanager.api.v1.schemas.common import (
    SourceName,
)
from uyemanager.api.v1.schemas.goals import (
    JobSpec,
    OptionOut,
    SubjectOut,
    option_out,
)
from uyemanager.jobs.errors import (
    StepErrorKind,
    error_kind,
)
from uyemanager.jobs.models import (
    Depth,
    EventKind,
    Goal,
    Job,
    JobEvent,
    JobState,
    JobStep,
    Repeat,
    StopRequest,
    WaitReason,
)


class JobCreate(JobSpec):
    repeat: Repeat | None = None
    estimated_requests: dict[SourceName, Annotated[int, Field(ge=0, le=2**31 - 1)]] = Field(
        default_factory=dict, description="Those of the preview, where it had any"
    )

    def estimates(self) -> dict[TaskSource, int]:
        return {source.task_source: count for source, count in self.estimated_requests.items()}


class StepOut(BaseModel):
    """One task of one source."""

    id: int
    source: SourceName
    sequence: int = Field(description="Steps of one source run in this order")
    kind: TaskKind
    target: str | None
    unit: str = Field(description="What `done` and `total` count")
    state: JobState
    large: bool
    estimated_requests: int | None
    done: int
    total: int | None
    requests: int
    wait_reason: WaitReason | None
    not_before: datetime | None
    stop_request: StopRequest | None = Field(description="Asked of a running step")
    counters: dict[str, int]
    error: str | None = Field(description="The raw text of the last failure")
    error_kind: StepErrorKind | None = Field(description="What that failure was, to say in words")
    started_at: datetime | None
    finished_at: datetime | None
    task_id: UUID | None

    @classmethod
    def of(cls, step: JobStep) -> Self:
        assert step.id is not None
        return cls(
            id=step.id,
            source=SourceName.of(step.source),
            sequence=step.sequence,
            kind=step.kind,
            target=step.target,
            unit=step.unit,
            state=step.state,
            large=step.large,
            estimated_requests=step.estimated_requests,
            done=step.done,
            total=step.total,
            requests=step.requests,
            wait_reason=step.wait_reason,
            not_before=step.not_before,
            stop_request=step.stop_request,
            counters=dict(step.counters),
            error=step.error,
            error_kind=error_kind(step.error) if step.error else None,
            started_at=step.started_at,
            finished_at=step.finished_at,
            task_id=step.task_id,
        )


class JobOut(BaseModel):
    id: UUID
    goal: Goal
    state: JobState
    sources: list[SourceName]
    query: str
    subjects: dict[SourceName, SubjectOut]
    depth: Depth | None
    options: dict[SourceName, dict[str, OptionOut]]
    large: bool
    position: int = Field(description="Zero unless the user has moved the job")
    created_at: datetime
    finished_at: datetime | None
    repeat: Repeat | None
    next_run_at: datetime | None
    repeat_of: UUID | None = Field(description="The first job of the series")
    steps: list[StepOut]

    @classmethod
    def of(cls, job: Job) -> Self:
        request = job.request
        return cls(
            id=job.id,
            goal=request.goal,
            state=job.state,
            sources=[SourceName.of(source) for source in request.sources],
            query=request.query,
            subjects={
                SourceName.of(source): SubjectOut.of(subject)
                for source, subject in request.subjects.items()
            },
            depth=request.depth,
            options={
                SourceName.of(source): {name: option_out(v) for name, v in options.items()}
                for source, options in request.options.items()
            },
            large=job.large,
            position=job.position,
            created_at=job.created_at,
            finished_at=job.finished_at,
            repeat=job.repeat,
            next_run_at=job.next_run_at,
            repeat_of=job.repeat_of,
            steps=[StepOut.of(step) for step in job.steps],
        )


class JobList(BaseModel):
    items: list[JobOut]
    total: int

    @classmethod
    def of(cls, jobs: Sequence[Job], *, total: int) -> Self:
        return cls(items=[JobOut.of(job) for job in jobs], total=total)


class JobMove(BaseModel):
    model_config = ConfigDict(extra="forbid")

    before: UUID | None = Field(description="The job to go before; null puts it last")


class JobRepeat(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repeat: Repeat | None = Field(description="Null stops the repeat")


def _with_kind(data: Mapping[str, Any]) -> dict[str, Any]:
    error = data.get("error")
    return {**data, "error_kind": error_kind(error)} if isinstance(error, str) else dict(data)


class JobEventOut(BaseModel):
    id: int
    job_id: UUID
    kind: EventKind
    at: datetime
    data: dict[str, Any] = Field(
        description="Of a step: source, kind, error with error_kind, and state or reason and until"
    )

    @classmethod
    def of(cls, event: JobEvent) -> Self:
        assert event.id is not None
        return cls(
            id=event.id,
            job_id=event.job_id,
            kind=event.kind,
            at=event.at,
            data=_with_kind(event.data),
        )


class EventList(BaseModel):
    items: list[JobEventOut]

    @classmethod
    def of(cls, events: Sequence[JobEvent]) -> Self:
        return cls(items=[JobEventOut.of(event) for event in events])
