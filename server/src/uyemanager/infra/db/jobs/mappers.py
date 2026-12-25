from collections.abc import Iterable
from datetime import datetime
from typing import Any

from uyecat.domain.models import (
    TaskKind,
    TaskSource,
)
from uyemanager.infra.db.jobs.models import (
    JobEventRow,
    JobRow,
    JobStepRow,
)
from uyemanager.jobs.models import (
    Depth,
    EventKind,
    Goal,
    Job,
    JobEvent,
    JobRequest,
    JobState,
    JobStep,
    OptionValue,
    Repeat,
    StopRequest,
    Subject,
    WaitReason,
)


def job_row(job: Job) -> dict[str, Any]:
    return {
        "id": job.id,
        "goal": job.request.goal,
        "request": _request_dict(job.request),
        "position": job.position,
        "repeat_every": job.repeat,
        "repeat_anchor": job.repeat_anchor,
        "next_run_at": job.next_run_at,
        "repeat_of": job.repeat_of,
        "created_at": job.created_at,
        "finished_at": job.finished_at,
    }


def step_row(step: JobStep) -> dict[str, Any]:
    """Map a step to a row, without the id the database gives it."""
    return {
        "job_id": step.job_id,
        "source": step.source,
        "sequence": step.sequence,
        "kind": step.kind,
        "target": step.target,
        "params": dict(step.params),
        "unit": step.unit,
        "state": step.state,
        "large": step.large,
        "estimated_requests": step.estimated_requests,
        "task_id": step.task_id,
        "lease_owner": step.lease_owner,
        "heartbeat_at": step.heartbeat_at,
        "stop_request": step.stop_request,
        "done": step.done,
        "total": step.total,
        "requests": step.requests,
        "not_before": step.not_before,
        "wait_reason": step.wait_reason,
        "failures": step.failures,
        "counters": dict(step.counters),
        "error": step.error,
        "started_at": step.started_at,
        "finished_at": step.finished_at,
    }


def to_job(row: JobRow, steps: Iterable[JobStepRow]) -> Job:
    return Job(
        id=row.id,
        request=_to_request(Goal(row.goal), row.request),
        steps=tuple(to_step(step) for step in steps),
        created_at=row.created_at,
        position=row.position,
        finished_at=row.finished_at,
        repeat=Repeat(row.repeat_every) if row.repeat_every else None,
        repeat_anchor=row.repeat_anchor,
        next_run_at=row.next_run_at,
        repeat_of=row.repeat_of,
    )


def to_step(row: JobStepRow) -> JobStep:
    return JobStep(
        id=row.id,
        job_id=row.job_id,
        source=TaskSource(row.source),
        sequence=row.sequence,
        kind=TaskKind(row.kind),
        target=row.target,
        params=row.params,
        unit=row.unit,
        state=JobState(row.state),
        large=row.large,
        estimated_requests=row.estimated_requests,
        task_id=row.task_id,
        lease_owner=row.lease_owner,
        heartbeat_at=row.heartbeat_at,
        stop_request=StopRequest(row.stop_request) if row.stop_request else None,
        done=row.done,
        total=row.total,
        requests=row.requests,
        not_before=row.not_before,
        wait_reason=WaitReason(row.wait_reason) if row.wait_reason else None,
        failures=row.failures,
        counters=row.counters,
        error=row.error,
        started_at=row.started_at,
        finished_at=row.finished_at,
    )


def event_row(event: JobEvent) -> dict[str, Any]:
    return {
        "job_id": event.job_id,
        "at": event.at,
        "kind": event.kind,
        "data": dict(event.data),
    }


def to_event(row: JobEventRow) -> JobEvent:
    return JobEvent(row.job_id, EventKind(row.kind), row.at, row.data, row.id)


def usage_row(source: TaskSource, hour: datetime, large: bool, requests: int) -> dict[str, Any]:
    return {"source": source, "hour": hour, "large": large, "requests": requests}


def _request_dict(request: JobRequest) -> dict[str, Any]:
    return {
        "query": request.query,
        "sources": list(request.sources),
        "subjects": {
            source.value: {"key": s.key, "name": s.name, "url": s.url}
            for source, s in request.subjects.items()
        },
        "depth": request.depth,
        "options": {source.value: dict(o) for source, o in request.options.items()},
    }


def _to_request(goal: Goal, raw: dict[str, Any]) -> JobRequest:
    return JobRequest(
        goal=goal,
        sources=tuple(TaskSource(source) for source in raw["sources"]),
        query=raw["query"],
        subjects={TaskSource(source): Subject(**s) for source, s in raw["subjects"].items()},
        depth=Depth(raw["depth"]) if raw["depth"] else None,
        options={
            TaskSource(source): {name: _to_option(value) for name, value in options.items()}
            for source, options in raw["options"].items()
        },
    )


def _to_option(value: Any) -> OptionValue:  # noqa: ANN401
    """JSON has no tuples."""
    return tuple(value) if isinstance(value, list) else value
