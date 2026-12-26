"""Settings, sources, builds and the overview."""

from datetime import datetime
from typing import Final, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from uyecat.domain.models import (
    TaskKind,
)
from uyemanager.api.v1.schemas.common import (
    SourceName,
)
from uyemanager.app.build_catalog import (
    BuildReason,
)
from uyemanager.jobs.build_queue import (
    BuildOverview,
)
from uyemanager.jobs.errors import (
    StepErrorKind,
    error_kind,
)
from uyemanager.jobs.models import (
    Depth,
    Goal,
    Job,
    JobState,
    JobStep,
    StopRequest,
    WaitReason,
)
from uyemanager.jobs.settings import (
    ScanSettings,
)
from uyemanager.jobs.status import (
    Attention,
    AttentionKind,
    Overview,
    SourceState,
)

# Seconds between two looks, while something is under way and otherwise.
_POLL_BUSY: Final = 2
_POLL_IDLE: Final = 30
_JOBS_SHOWN: Final = 20


def _help(name: str) -> str:
    return ScanSettings.model_fields[name].description or ""


class ScanSettingsValues(BaseModel):
    spotify_daily_ceiling: int | None = Field(description=_help("spotify_daily_ceiling"))
    discogs_daily_ceiling: int | None = Field(description=_help("discogs_daily_ceiling"))
    bandcamp_daily_ceiling: int | None = Field(description=_help("bandcamp_daily_ceiling"))
    large_job_requests: int = Field(description=_help("large_job_requests"))
    slice_requests: int = Field(description=_help("slice_requests"))
    stale_after_days: int = Field(description=_help("stale_after_days"))
    catalog_max_age_hours: int = Field(description=_help("catalog_max_age_hours"))
    notify_failures: bool = Field(description=_help("notify_failures"))
    notify_finished: bool = Field(description=_help("notify_finished"))
    notify_login: bool = Field(description=_help("notify_login"))
    notify_long_job_minutes: int = Field(description=_help("notify_long_job_minutes"))


class ScanSettingsOut(ScanSettingsValues):
    defaults: ScanSettingsValues = Field(description="What a setting is unless it is changed")

    @classmethod
    def of(cls, settings: ScanSettings) -> Self:
        defaults = ScanSettings().model_dump()
        return cls.model_validate(settings.model_dump() | {"defaults": defaults})


class ScanSettingsChange(BaseModel):
    """Only what is sent is changed. The values are checked as the worker reads them."""

    model_config = ConfigDict(extra="forbid")

    spotify_daily_ceiling: int | None = None
    discogs_daily_ceiling: int | None = None
    bandcamp_daily_ceiling: int | None = None
    large_job_requests: int | None = None
    slice_requests: int | None = None
    stale_after_days: int | None = None
    catalog_max_age_hours: int | None = None
    notify_failures: bool | None = None
    notify_finished: bool | None = None
    notify_login: bool | None = None
    notify_long_job_minutes: int | None = None


class BuildOut(BaseModel):
    built_at: datetime | None = Field(description="The last good build")
    due: bool
    reasons: list[BuildReason] = Field(description="Why the catalog is behind what is stored")
    requested_at: datetime | None
    running_since: datetime | None
    finished_at: datetime | None = Field(description="Of the last build a worker has ended")
    error: str | None
    next_at: datetime | None = Field(description="Before then no build starts unasked")

    @classmethod
    def of(cls, build: BuildOverview) -> Self:
        return cls(
            built_at=build.built_at,
            due=build.due,
            reasons=list(build.reasons),
            requested_at=build.requested_at,
            running_since=build.running_since,
            finished_at=build.finished_at,
            error=build.error,
            next_at=build.next_at,
        )


class SourceLogin(BaseModel):
    logged_in: bool
    missing_scopes: list[str] = Field(description="Of those the goals need")
    renewal_failed: bool = Field(description="Spotify refused to renew it")


class SourceWait(BaseModel):
    reason: WaitReason
    until: datetime
    endpoint: str = Field(description="The endpoints a refusal was about, where known")


class RunningStep(BaseModel):
    job_id: UUID
    step_id: int
    kind: TaskKind
    unit: str
    done: int
    total: int | None


class SourceOut(BaseModel):
    source: SourceName
    configured: bool = Field(description="Whether it has its keys or token")
    missing_variables: list[str] = Field(description="Environment variables that are still to set")
    login: SourceLogin | None = Field(description="Only for Spotify")
    requests_24h: int
    large_requests_24h: int = Field(description="Those that count towards the daily ceiling")
    daily_ceiling: int | None = Field(description="Set by the user; not a limit of the source")
    waiting: list[SourceWait]
    running: RunningStep | None
    queued_steps: int

    @classmethod
    def of(cls, state: SourceState) -> Self:
        login = state.login
        running = None
        if state.running:
            step = state.running.step
            assert step.id is not None
            running = RunningStep(
                job_id=state.running.job_id,
                step_id=step.id,
                kind=step.kind,
                unit=step.unit,
                done=step.done,
                total=step.total,
            )
        return cls(
            source=SourceName.of(state.source),
            configured=state.configured,
            missing_variables=list(state.missing_variables),
            login=SourceLogin(
                logged_in=login.logged_in,
                missing_scopes=list(login.missing_scopes),
                renewal_failed=login.renewal_failed,
            )
            if login
            else None,
            requests_24h=state.requests,
            large_requests_24h=state.large_requests,
            daily_ceiling=state.daily_ceiling,
            waiting=[
                SourceWait(reason=wait.reason, until=wait.until, endpoint=wait.endpoint)
                for wait in state.waiting
            ],
            running=running,
            queued_steps=state.queued,
        )


class SourceList(BaseModel):
    items: list[SourceOut]


def _name(job: Job) -> str:
    """Say what the job is about; empty for a goal about the library."""
    return next((subject.name for subject in job.request.subjects.values()), "")


class StepProgress(BaseModel):
    source: SourceName
    state: JobState
    unit: str
    done: int
    total: int | None
    wait_reason: WaitReason | None
    not_before: datetime | None
    stop_request: StopRequest | None = Field(description="Asked of a running step")

    @classmethod
    def of(cls, step: JobStep) -> Self:
        return cls(
            source=SourceName.of(step.source),
            state=step.state,
            unit=step.unit,
            done=step.done,
            total=step.total,
            wait_reason=step.wait_reason,
            not_before=step.not_before,
            stop_request=step.stop_request,
        )


class JobBrief(BaseModel):
    id: UUID
    goal: Goal
    name: str = Field(description="The subject, empty for a goal about the library")
    depth: Depth | None
    state: JobState
    steps: list[StepProgress]

    @classmethod
    def of(cls, job: Job) -> Self:
        return cls(
            id=job.id,
            goal=job.request.goal,
            name=_name(job),
            depth=job.request.depth,
            state=job.state,
            steps=[StepProgress.of(step) for step in job.steps],
        )


class JobCounts(BaseModel):
    """Of the unfinished jobs."""

    total: int
    running: int
    queued: int
    waiting: int
    paused: int


class AttentionOut(BaseModel):
    kind: AttentionKind
    message: str
    error_kind: StepErrorKind | None = Field(description="Of a failed job, what went wrong")
    source: SourceName | None
    job_id: UUID | None
    goal: Goal | None
    name: str | None

    @classmethod
    def of(cls, attention: Attention) -> Self:
        job = attention.job
        return cls(
            kind=attention.kind,
            message=attention.message,
            error_kind=error_kind(attention.message)
            if attention.kind is AttentionKind.failed_job
            else None,
            source=SourceName.of(attention.source) if attention.source else None,
            job_id=job.id if job else None,
            goal=job.request.goal if job else None,
            name=_name(job) if job else None,
        )


class OverviewOut(BaseModel):
    generated_at: datetime
    poll_after_seconds: int
    jobs: list[JobBrief] = Field(description="The head of the queue, running jobs among it")
    counts: JobCounts
    sources: list[SourceOut]
    build: BuildOut
    attention: list[AttentionOut]

    @classmethod
    def of(cls, overview: Overview) -> Self:
        states = [job.state for job in overview.queue]
        # Running ones first: a long queue must not push them out of the answer.
        head = sorted(overview.queue, key=lambda job: job.state is not JobState.running)
        return cls(
            generated_at=overview.at,
            poll_after_seconds=_POLL_BUSY if overview.busy else _POLL_IDLE,
            jobs=[JobBrief.of(job) for job in head[:_JOBS_SHOWN]],
            counts=JobCounts(
                total=len(states),
                running=states.count(JobState.running),
                queued=states.count(JobState.queued),
                waiting=states.count(JobState.waiting),
                paused=states.count(JobState.paused),
            ),
            sources=[SourceOut.of(state) for state in overview.sources],
            build=BuildOut.of(overview.build),
            attention=[AttentionOut.of(item) for item in overview.attention],
        )
