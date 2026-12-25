"""What may happen to a step, and what follows from it for the job. Pure.

Every change of state goes through ``_move``, which refuses the ones not in ``ALLOWED``.
"""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Final

from uyemanager.jobs.models import (
    EventKind,
    Job,
    JobEvent,
    JobState,
    JobStateError,
    JobStep,
    StopRequest,
    WaitReason,
)
from uyemanager.jobs.schedule import (
    next_run,
)

ALLOWED: Final[Mapping[JobState, frozenset[JobState]]] = {
    JobState.queued: frozenset(
        {JobState.running, JobState.waiting, JobState.paused, JobState.cancelled, JobState.failed}
    ),
    JobState.waiting: frozenset(
        {JobState.running, JobState.waiting, JobState.paused, JobState.cancelled}
    ),
    JobState.running: frozenset(JobState) - {JobState.running},
    JobState.paused: frozenset(
        {JobState.queued, JobState.waiting, JobState.cancelled, JobState.failed}
    ),
    JobState.succeeded: frozenset(),
    JobState.partial: frozenset(),
    JobState.failed: frozenset(),
    JobState.cancelled: frozenset(),
}

MAX_FAILURES = 5
_FIRST_RETRY = timedelta(minutes=1)
EARLIER_STEP_FAILED = "not run: an earlier step failed"


class Result(StrEnum):
    """How a slice of a step ended."""

    succeeded = "succeeded"
    # Over, with something missing that another slice would not bring.
    partial = "partial"
    failed = "failed"
    # There is more to do: the budget of the slice is spent, or it was asked to stop.
    unfinished = "unfinished"
    quota = "quota"
    daily_ceiling = "daily_ceiling"
    # Failed, but trying again may help.
    retry = "retry"


@dataclass(frozen=True, slots=True)
class Outcome:
    """What a worker reports of a slice. ``error`` must not quote stored Discogs content."""

    result: Result
    error: str | None = None
    # When a spent quota or ceiling lets the step go on.
    until: datetime | None = None


_WAITS = {Result.quota: WaitReason.quota, Result.daily_ceiling: WaitReason.daily_ceiling}
_ENDS = {
    Result.succeeded: JobState.succeeded,
    Result.partial: JobState.partial,
    Result.failed: JobState.failed,
}


def claim(step: JobStep, owner: str, now: datetime) -> JobStep:
    return _move(
        step,
        JobState.running,
        lease_owner=owner,
        heartbeat_at=now,
        not_before=None,
        wait_reason=None,
        error=None,
        started_at=step.started_at or now,
    )


def hold(step: JobStep, until: datetime) -> JobStep:
    """Keep a large step back until the daily ceiling lets it go on."""
    reason = WaitReason.daily_ceiling
    return _move(step, JobState.waiting, not_before=until, wait_reason=reason)


def settle(step: JobStep, outcome: Outcome, now: datetime) -> JobStep:
    """End a slice. What has ended by itself has ended, whatever was asked for meanwhile."""
    result = outcome.result
    if step.stop_request is StopRequest.cancel and result not in {
        Result.succeeded,
        Result.partial,
    }:
        return _move(step, JobState.cancelled, now, error=outcome.error)
    if result is Result.retry and step.failures >= MAX_FAILURES:
        return _move(step, JobState.failed, now, error=outcome.error)
    if result in _ENDS:
        return _move(step, _ENDS[result], now, error=outcome.error)
    step = _with_wait(step, outcome, now)
    if step.stop_request is StopRequest.pause:
        return _move(step, JobState.paused)
    return _move(step, _idle(step, now))


def _with_wait(step: JobStep, outcome: Outcome, now: datetime) -> JobStep:
    if outcome.result is Result.unfinished:
        return replace(step, failures=0, error=None)
    if outcome.result is Result.retry:
        until, reason = now + retry_delay(step.failures), WaitReason.retry
        step = replace(step, failures=step.failures + 1)
    else:
        until, reason = outcome.until or now, _WAITS[outcome.result]
    return replace(step, not_before=until, wait_reason=reason, error=outcome.error)


def retry_delay(failures: int) -> timedelta:
    """How long to wait after a failure that *failures* others precede: 1, 4, 16, 64, 256 min."""
    return _FIRST_RETRY * int(4**failures)


def pause(step: JobStep) -> JobStep:
    """Pause a step, or ask for it. It keeps what it was waiting for."""
    if step.state is JobState.running:
        return replace(step, stop_request=step.stop_request or StopRequest.pause)
    return step if _settled(step) else _move(step, JobState.paused)


def go_on(step: JobStep, now: datetime) -> JobStep:
    """Undo a pause, or a request for one that was not obeyed yet."""
    if step.state is JobState.running and step.stop_request is StopRequest.pause:
        return replace(step, stop_request=None)
    return _move(step, _idle(step, now)) if step.state is JobState.paused else step


def cancel(step: JobStep, now: datetime) -> JobStep:
    if step.state is JobState.running:
        return replace(step, stop_request=StopRequest.cancel)
    return step if step.state.over else _move(step, JobState.cancelled, now)


def with_step(job: Job, changed: JobStep, now: datetime) -> Job:
    """Put a changed step back, and end the steps that needed it if it has failed."""
    steps = []
    for step in job.steps:
        if step.id == changed.id:
            steps.append(changed)
        elif (
            changed.state is JobState.failed
            and step.source is changed.source
            and step.sequence > changed.sequence
            and not step.state.over
        ):
            steps.append(_move(step, JobState.failed, now, error=EARLIER_STEP_FAILED))
        else:
            steps.append(step)
    return closed(replace(job, steps=tuple(steps)), now)


def closed(job: Job, now: datetime) -> Job:
    """End a job whose steps are all over, and say when it runs next."""
    if job.finished_at is not None or not job.state.over:
        return job
    return scheduled(replace(job, finished_at=now), now)


def scheduled(job: Job, now: datetime) -> Job:
    """Set the next run of a job that is over; a repeat of an unfinished one waits for its end."""
    if job.repeat is None:
        return replace(job, repeat_anchor=None, next_run_at=None)
    anchor = job.repeat_anchor or job.created_at
    due = next_run(anchor, job.repeat, now) if job.finished_at is not None else None
    return replace(job, repeat_anchor=anchor, next_run_at=due)


def events_between(before: Job, after: Job, now: datetime) -> list[JobEvent]:
    """Tell what a change means to the user. Ordinary slices are not worth an event."""
    events = []
    old = {step.id: step.state for step in before.steps}
    for step in after.steps:
        if step.state is old[step.id]:
            continue
        data = {"source": step.source.value, "kind": step.kind.value, "error": step.error}
        if step.state is JobState.waiting and step.not_before and step.wait_reason:
            data |= {"reason": step.wait_reason.value, "until": step.not_before.isoformat()}
            events.append(JobEvent(after.id, EventKind.step_waiting, now, data))
        elif step.state.over:
            data["state"] = step.state.value
            events.append(JobEvent(after.id, EventKind.step_finished, now, data))
    if after.finished_at and not before.finished_at:
        data = {"state": after.state.value}
        events.append(JobEvent(after.id, EventKind.finished, now, data))
    return events


def _settled(step: JobStep) -> bool:
    return step.state.over or step.state is JobState.paused


def _idle(step: JobStep, now: datetime) -> JobState:
    """Choose the state of a step nobody works on, by whether it has something to wait for."""
    waits = step.not_before is not None and step.not_before > now
    return JobState.waiting if waits else JobState.queued


def _move(
    step: JobStep,
    to: JobState,
    finished_at: datetime | None = None,
    **changes: Any,  # noqa: ANN401
) -> JobStep:
    if to not in ALLOWED[step.state]:
        raise JobStateError(f"a step cannot go from {step.state} to {to}")
    if to is not JobState.running:
        changes |= {"lease_owner": None, "heartbeat_at": None, "stop_request": None}
    if to is JobState.queued or to.over:
        changes |= {"not_before": None, "wait_reason": None}
    return replace(step, state=to, finished_at=finished_at, **changes)
