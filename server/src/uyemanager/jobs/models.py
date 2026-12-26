"""Jobs, their steps and what is recorded about them. Pure.

A job is a wish of the user, as "all releases of this artist". The planner turns it into steps,
each of them one task of one source. ``ops.tasks`` stays the record of what a step did.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from uyecat.domain.errors import (
    ScraperError,
)
from uyecat.domain.models import (
    TaskKind,
    TaskSource,
)

type OptionValue = bool | int | str | tuple[str, ...] | None


class JobError(ScraperError):
    """A job cannot be made, or cannot do what was asked of it."""


class JobNotFoundError(JobError):
    """No job has this id."""


class InvalidJobError(JobError):
    """The request does not fit the goal."""


class JobStateError(JobError):
    """The job is not in a state that allows this."""


class LeaseLostError(JobError):
    """The step is no longer held by this worker, so what it says about it does not count."""


class SourceBusyError(JobError):
    """Another worker has just started a step of the same source."""


class Goal(StrEnum):
    """What a job is for. ``goals.py`` says what each takes, ``planner.py`` what it does.

    A goal "artists similar to these" would go here once Spotify, or another source, answers for
    them: a set of artists like the ones below, with a scan step of its own before the deepening.
    """

    artist_releases = "artist_releases"
    artist_appearances = "artist_appearances"
    label_releases = "label_releases"
    followed_artists = "followed_artists"
    own_playlists = "own_playlists"
    saved_albums = "saved_albums"
    saved_tracks = "saved_tracks"
    playlist = "playlist"
    bandcamp_account = "bandcamp_account"
    bandcamp_release = "bandcamp_release"


class Depth(StrEnum):
    """How far a goal about a set of artists goes."""

    # The list itself, with the artists on it.
    listed = "listed"
    # And then every release of these artists.
    releases = "releases"


class Repeat(StrEnum):
    day = "day"
    week = "week"
    month = "month"


class JobState(StrEnum):
    """The state of a step, and of a job, whose state follows from its steps."""

    queued = "queued"
    running = "running"
    # Not before a known moment; `WaitReason` says why.
    waiting = "waiting"
    paused = "paused"
    succeeded = "succeeded"
    # Over, and something is missing.
    partial = "partial"
    failed = "failed"
    cancelled = "cancelled"

    @property
    def over(self) -> bool:
        return self in _OVER


_OVER = frozenset({JobState.succeeded, JobState.partial, JobState.failed, JobState.cancelled})


class WaitReason(StrEnum):
    # The source refuses requests until then.
    quota = "quota"
    # Large steps have spent the daily ceiling the user has set.
    daily_ceiling = "daily_ceiling"
    # The last attempt failed in a way that may pass.
    retry = "retry"


class StopRequest(StrEnum):
    """Asked of a running step; its worker obeys at the next safe boundary."""

    pause = "pause"
    cancel = "cancel"


class EventKind(StrEnum):
    created = "created"
    step_started = "step_started"
    step_waiting = "step_waiting"
    step_finished = "step_finished"
    paused = "paused"
    continued = "continued"
    cancelled = "cancelled"
    finished = "finished"
    repeat_changed = "repeat_changed"
    # A repeat passed over sources whose artist or label the user has hidden.
    skipped_hidden = "skipped_hidden"


@dataclass(frozen=True, slots=True)
class Subject:
    """What a goal is about, as one source knows it. Confirmed by the user before the job runs.

    ``key`` is what the task needs: a Spotify or Discogs id, a Bandcamp URL, the text of a label
    for Spotify, which has no labels. ``detail``, ``image_url``, ``followers`` and ``genres``
    only help to choose and are not stored.
    """

    key: str
    name: str
    url: str = ""
    detail: str = ""
    image_url: str = ""
    followers: int | None = None
    genres: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class JobRequest:
    goal: Goal
    sources: tuple[TaskSource, ...]
    # The name or link that was typed.
    query: str = ""
    subjects: Mapping[TaskSource, Subject] = field(default_factory=dict)
    depth: Depth | None = None
    options: Mapping[TaskSource, Mapping[str, OptionValue]] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class JobStep:
    """One task of one source. ``kind``, ``target`` and ``params`` are those of ``ops.tasks``.

    So a step is read back by the functions that resume a task (``app/resume.py``).
    """

    job_id: UUID
    source: TaskSource
    # Steps of one source run in this order, those of different sources side by side.
    sequence: int
    kind: TaskKind
    target: str | None
    params: Mapping[str, Any]
    # What the progress counts: releases, artists, playlists, items.
    unit: str
    state: JobState = JobState.queued
    # Large steps let the others go first and are held to the daily ceiling.
    large: bool = False
    estimated_requests: int | None = None
    id: int | None = None
    task_id: UUID | None = None
    lease_owner: str | None = None
    heartbeat_at: datetime | None = None
    stop_request: StopRequest | None = None
    done: int = 0
    total: int | None = None
    requests: int = 0
    not_before: datetime | None = None
    wait_reason: WaitReason | None = None
    # Failed attempts since the last one that got somewhere.
    failures: int = 0
    counters: Mapping[str, int] = field(default_factory=dict)
    error: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Job:
    id: UUID
    request: JobRequest
    steps: tuple[JobStep, ...]
    created_at: datetime
    # Zero unless the user has moved the job; the lowest goes first.
    position: int = 0
    finished_at: datetime | None = None
    repeat: Repeat | None = None
    # The date the runs are counted from, so that a month from January 31 is always the last day.
    repeat_anchor: datetime | None = None
    # Set once the job is over. The run it announces takes the repeat over.
    next_run_at: datetime | None = None
    # The first job of the series this one belongs to.
    repeat_of: UUID | None = None

    @property
    def state(self) -> JobState:
        return state_of(self.steps)

    @property
    def large(self) -> bool:
        return any(step.large for step in self.steps if not step.state.over)

    @property
    def queue_key(self) -> tuple[int, bool, datetime, UUID]:
        """The order of the queue. Each source sorts its steps so too, by the size of the step."""
        return self.position, self.large, self.created_at, self.id

    @property
    def series(self) -> UUID:
        return self.repeat_of or self.id


@dataclass(frozen=True, slots=True)
class JobEvent:
    job_id: UUID
    kind: EventKind
    at: datetime
    data: Mapping[str, Any] = field(default_factory=dict)
    id: int | None = None


def state_of(steps: tuple[JobStep, ...]) -> JobState:
    """Derive the state of a job.

    While work is left, only the first unfinished step of each source counts: those behind it
    could not go on anyway. The liveliest state wins. When all is over, one cancelled step means
    that the user has cancelled the job, and steps that disagree make it partial.
    """
    fronts: dict[TaskSource, JobStep] = {}
    for step in sorted(steps, key=lambda s: s.sequence):
        if not step.state.over:
            fronts.setdefault(step.source, step)
    if fronts:
        states = {step.state for step in fronts.values()}
        lively = (JobState.running, JobState.queued, JobState.waiting, JobState.paused)
        return next(state for state in lively if state in states)
    states = {step.state for step in steps}
    if JobState.cancelled in states:
        return JobState.cancelled
    return states.pop() if len(states) == 1 else JobState.partial
