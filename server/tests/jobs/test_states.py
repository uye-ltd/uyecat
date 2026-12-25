"""What a step may do, and what the state of a job is made of."""

from dataclasses import replace
from datetime import timedelta
from itertools import product
from uuid import UUID, uuid4

import pytest

from tests.jobs.fakes import (
    BANDCAMP,
    DISCOGS,
    NOW,
    SPOTIFY,
    artist_job,
)
from uyecat.domain.models import (
    TaskKind,
    TaskSource,
)
from uyemanager.jobs.models import (
    EventKind,
    Job,
    JobState,
    JobStateError,
    JobStep,
    Repeat,
    StopRequest,
    WaitReason,
    state_of,
)
from uyemanager.jobs.transitions import (
    ALLOWED,
    EARLIER_STEP_FAILED,
    MAX_FAILURES,
    Outcome,
    Result,
    cancel,
    claim,
    events_between,
    go_on,
    hold,
    pause,
    settle,
    with_step,
)

queued, running, waiting, paused = (
    JobState.queued,
    JobState.running,
    JobState.waiting,
    JobState.paused,
)
succeeded, partial, failed, cancelled = (
    JobState.succeeded,
    JobState.partial,
    JobState.failed,
    JobState.cancelled,
)
LATER = NOW + timedelta(hours=3)
JOB = uuid4()


def step(
    state: JobState = queued,
    source: TaskSource = SPOTIFY,
    sequence: int = 0,
    *,
    job_id: UUID = JOB,
    stop: StopRequest | None = None,
) -> JobStep:
    return JobStep(
        job_id,
        source,
        sequence,
        TaskKind.artist_catalog,
        "x",
        {},
        "releases",
        state=state,
        id=sequence + 10 * list(TaskSource).index(source),
        lease_owner="w" if state is running else None,
        heartbeat_at=NOW if state is running else None,
        not_before=LATER if state is waiting else None,
        wait_reason=WaitReason.quota if state is waiting else None,
        stop_request=stop,
    )


# -- The state of a job ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("steps", "expected"),
    [
        ([step(queued), step(running, DISCOGS)], running),
        ([step(waiting), step(queued, DISCOGS)], queued),
        ([step(waiting), step(paused, DISCOGS)], waiting),
        ([step(paused), step(succeeded, DISCOGS)], paused),
        # A step behind another one is queued only on paper.
        ([step(waiting), step(queued, sequence=1)], waiting),
        ([step(succeeded), step(queued, sequence=1)], queued),
        ([step(succeeded), step(succeeded, DISCOGS)], succeeded),
        ([step(failed), step(failed, DISCOGS)], failed),
        ([step(succeeded), step(failed, DISCOGS)], partial),
        ([step(succeeded), step(partial, DISCOGS), step(succeeded, BANDCAMP)], partial),
        ([step(succeeded), step(cancelled, DISCOGS)], cancelled),
    ],
)
def test_the_state_of_a_job_follows_from_its_steps(
    steps: list[JobStep], expected: JobState
) -> None:
    assert state_of(tuple(steps)) is expected
    assert state_of(tuple(reversed(steps))) is expected


# -- Transitions -------------------------------------------------------------------------------


def test_every_state_has_its_transitions_and_the_last_ones_have_none() -> None:
    assert set(ALLOWED) == set(JobState)
    assert {state for state, to in ALLOWED.items() if not to} == {s for s in JobState if s.over}


def test_a_claim_takes_only_a_step_that_may_run() -> None:
    held = claim(step(waiting), "w1", NOW)

    assert (held.state, held.lease_owner, held.heartbeat_at) == (running, "w1", NOW)
    assert (held.not_before, held.wait_reason, held.started_at) == (None, None, NOW)
    for state in (running, paused, succeeded, failed, cancelled):
        with pytest.raises(JobStateError):
            claim(step(state), "w2", NOW)


@pytest.mark.parametrize(
    ("outcome", "stop", "expected"),
    [
        (Result.succeeded, None, succeeded),
        (Result.partial, None, partial),
        (Result.failed, None, failed),
        (Result.unfinished, None, queued),
        (Result.quota, None, waiting),
        (Result.daily_ceiling, None, waiting),
        (Result.retry, None, waiting),
        # The work was over before anybody noticed the request.
        (Result.succeeded, StopRequest.cancel, succeeded),
        (Result.succeeded, StopRequest.pause, succeeded),
        (Result.failed, StopRequest.pause, failed),
        (Result.unfinished, StopRequest.pause, paused),
        (Result.quota, StopRequest.pause, paused),
        *product(
            (Result.unfinished, Result.quota, Result.retry), [StopRequest.cancel], [cancelled]
        ),
        (Result.failed, StopRequest.cancel, cancelled),
    ],
)
def test_a_slice_leaves_its_step_in_a_state(
    outcome: Result, stop: StopRequest | None, expected: JobState
) -> None:
    after = settle(step(running, stop=stop), Outcome(outcome, "why", LATER), NOW)

    assert after.state is expected
    assert (after.lease_owner, after.heartbeat_at, after.stop_request) == (None, None, None)
    assert (after.finished_at is not None) is expected.over


def test_a_paused_step_still_waits_for_the_quota_when_it_goes_on() -> None:
    after = settle(step(running, stop=StopRequest.pause), Outcome(Result.quota, "", LATER), NOW)

    assert (go_on(after, NOW).state, go_on(after, NOW).wait_reason) == (waiting, WaitReason.quota)
    assert go_on(after, LATER).state is queued


def test_retries_come_further_apart_and_end() -> None:
    now, waits, current = NOW, [], step(running)
    for _ in range(MAX_FAILURES):
        current = settle(current, Outcome(Result.retry, "network"), now)
        assert current.not_before is not None
        waits.append((current.not_before - now).total_seconds() / 60)
        now = current.not_before
        current = claim(current, "w", now)
    assert waits == [1, 4, 16, 64, 256]
    assert settle(current, Outcome(Result.retry, "network"), now).state is failed

    # A slice that got somewhere starts the count again.
    better = settle(current, Outcome(Result.unfinished), now)
    assert (better.failures, better.error) == (0, None)


def test_a_running_step_is_asked_and_an_idle_one_obeys() -> None:
    assert pause(step(running)).stop_request is StopRequest.pause
    assert cancel(step(running), NOW).stop_request is StopRequest.cancel
    asked = cancel(pause(step(running)), NOW)
    assert asked.stop_request is StopRequest.cancel
    assert pause(asked).stop_request is StopRequest.cancel
    assert go_on(pause(step(running)), NOW).stop_request is None
    assert go_on(asked, NOW).stop_request is StopRequest.cancel

    for state in (queued, waiting):
        assert pause(step(state)).state is paused
        assert cancel(step(state), NOW).state is cancelled
        assert go_on(step(state), NOW) == step(state)
    for state in (succeeded, partial, failed, cancelled):
        assert pause(step(state)) == cancel(step(state), NOW) == go_on(step(state), NOW)
    assert hold(step(queued), LATER).wait_reason is WaitReason.daily_ceiling


def test_a_failed_step_takes_those_behind_it_along() -> None:
    steps = (step(running), step(paused, sequence=1), step(queued, DISCOGS))
    job = Job(JOB, artist_job(SPOTIFY, DISCOGS), steps, NOW)

    after = with_step(job, settle(steps[0], Outcome(Result.failed, "gone"), NOW), NOW)

    assert [s.state for s in after.steps] == [failed, failed, queued]
    assert after.steps[1].error == EARLIER_STEP_FAILED
    assert (after.state, after.finished_at) == (queued, None)

    last = claim(after.steps[2], "w", NOW)
    done = with_step(after, settle(last, Outcome(Result.succeeded), LATER), LATER)
    assert (done.state, done.finished_at, done.next_run_at) == (partial, LATER, None)
    kinds = [event.kind for event in events_between(after, done, LATER)]
    assert kinds == [EventKind.step_finished, EventKind.finished]


def test_a_partial_step_lets_the_next_one_run_and_the_end_sets_the_next_run() -> None:
    steps = (step(running), step(queued, sequence=1))
    job = Job(JOB, artist_job(SPOTIFY), steps, NOW, repeat=Repeat.week, repeat_anchor=NOW)

    after = with_step(job, settle(steps[0], Outcome(Result.partial), NOW), NOW)
    assert (after.steps[1].state, after.next_run_at) == (queued, None)

    last = claim(after.steps[1], "w", NOW)
    end = NOW + timedelta(days=15)
    done = with_step(after, settle(last, Outcome(Result.succeeded), end), end)
    assert done.next_run_at == NOW + timedelta(days=21)


def test_ordinary_slices_are_not_worth_an_event() -> None:
    job = Job(JOB, artist_job(SPOTIFY), (step(running),), NOW)
    ends = {
        result: events_between(job, with_step(job, settle(job.steps[0], outcome, NOW), NOW), NOW)
        for result in (Result.unfinished, Result.quota)
        for outcome in [Outcome(result, "spent", LATER)]
    }
    assert ends[Result.unfinished] == []
    (event,) = ends[Result.quota]
    assert (event.kind, event.data["reason"], event.data["until"]) == (
        EventKind.step_waiting,
        "quota",
        LATER.isoformat(),
    )


def test_the_queue_goes_by_position_then_size_then_age() -> None:
    def job(position: int, minutes: int, *, large: bool = False) -> Job:
        steps = (replace(step(), large=large),)
        created = NOW + timedelta(minutes=minutes)
        return Job(uuid4(), artist_job(SPOTIFY), steps, created, position=position)

    first, short, young, big, last = (
        job(-1, 9, large=True),
        job(0, 1),
        job(0, 2),
        job(0, 0, large=True),
        job(1, 0),
    )
    jobs = [last, big, young, short, first]
    assert sorted(jobs, key=lambda j: j.queue_key) == [first, short, young, big, last]
