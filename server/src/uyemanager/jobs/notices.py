"""What the user is told in Telegram, and when. Pure.

A message is written into the outbox in the transaction of the event it is about, under a key that
names that event, so it is told once. It names a job by what the user typed, else by the name of
the Spotify or Bandcamp entry the user confirmed. It never holds a name or a title from Discogs,
whose stored data is shown by the web client alone, nor the text of an error, which may quote it.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final
from uuid import UUID, uuid4

from uyecat.domain.models import (
    TaskSource,
)
from uyemanager.jobs.errors import (
    StepErrorKind,
    error_kind,
)
from uyemanager.jobs.models import (
    Goal,
    Job,
    JobState,
    JobStep,
)
from uyemanager.jobs.settings import (
    ScanSettings,
)
from uyemanager.jobs.transitions import (
    EARLIER_STEP_FAILED,
)

# What is not delivered by then is old news.
EXPIRES_AFTER: Final = timedelta(hours=24)
_LONGEST_TITLE: Final = 200


class NoticeKind(StrEnum):
    job_failed = "job_failed"
    job_finished = "job_finished"
    login_lost = "login_lost"
    build_failed = "build_failed"
    reparse_failed = "reparse_failed"
    test = "test"


@dataclass(frozen=True, slots=True)
class Notice:
    kind: NoticeKind
    # Names the event, so that it is told once.
    key: str
    at: datetime
    title: str
    body: str
    # The page of the web client about it, without the host.
    path: str = ""
    # Without sound.
    silent: bool = False


@dataclass(frozen=True, slots=True)
class OutgoingMessage:
    """A message of the outbox that is to be sent now."""

    id: UUID
    title: str
    body: str
    path: str
    silent: bool
    # With this one.
    attempts: int


@dataclass(frozen=True, slots=True)
class OutboxState:
    pending: int
    last_sent_at: datetime | None
    # Of the last attempt that failed, in our own words.
    error: str | None
    error_at: datetime | None


def wanted(kind: NoticeKind, settings: ScanSettings) -> bool:
    """Whether the user wants messages of this kind. One asked for by hand is always sent."""
    switch = {
        NoticeKind.job_failed: settings.notify_failures,
        NoticeKind.build_failed: settings.notify_failures,
        NoticeKind.reparse_failed: settings.notify_failures,
        NoticeKind.job_finished: settings.notify_finished,
        NoticeKind.login_lost: settings.notify_login,
    }
    return switch.get(kind, True)


_SENTENCES: Final[Mapping[Goal, tuple[str, str]]] = {
    # With a name, and without one.
    Goal.artist_releases: ("All releases by {}", "All releases by an artist"),
    Goal.artist_appearances: ("Everything {} appears on", "Everything an artist appears on"),
    Goal.label_releases: ("All releases on the label {}", "All releases on a label"),
    Goal.followed_artists: ("Followed artists", "Followed artists"),
    Goal.own_playlists: ("Artists of your playlists", "Artists of your playlists"),
    Goal.saved_albums: ("Saved albums", "Saved albums"),
    Goal.saved_tracks: ("Saved tracks", "Saved tracks"),
    Goal.playlist: ("Playlist {}", "A playlist"),
    Goal.bandcamp_account: ("Bandcamp account {}", "A Bandcamp account"),
    Goal.bandcamp_release: ("Bandcamp release {}", "A Bandcamp release"),
}


def sentence(job: Job) -> str:
    """Say what a job is for, in words that may leave this server."""
    named, unnamed = _SENTENCES[job.request.goal]
    name = _name(job)
    return named.format(name) if name else unnamed


def _name(job: Job) -> str:
    typed = job.request.query.strip()
    # A link says nothing to a reader, and one of Discogs holds its name.
    if typed and "://" not in typed and not typed.startswith("spotify:"):
        return typed
    subjects = job.request.subjects
    confirmed = (subjects.get(source) for source in (TaskSource.spotify, TaskSource.bandcamp))
    return next((subject.name for subject in confirmed if subject and subject.name), "")


_REASONS: Final[Mapping[StepErrorKind, str]] = {
    StepErrorKind.unreachable: "it did not answer",
    StepErrorKind.source_error: "it answered with an error",
    StepErrorKind.quota: "it kept refusing requests",
    StepErrorKind.login: "a login or token is missing or was refused",
    StepErrorKind.not_found: "it does not have what was asked for",
    StepErrorKind.playlists_unread: "some playlists could not be read",
    StepErrorKind.worker_lost: "the worker stopped during the run",
    StepErrorKind.no_progress: "the run stopped making progress",
    StepErrorKind.unexpected: "the application failed; see the worker log",
    StepErrorKind.other: "the run failed",
}


def step_failed(job: Job, step: JobStep, now: datetime) -> Notice | None:
    """Tell of a step that failed for good; not of those that failed only because it did."""
    if step.state is not JobState.failed or step.error == EARLIER_STEP_FAILED:
        return None
    kind = error_kind(step.error or "")
    if kind is StepErrorKind.login:
        action = "Check the source on the Settings page, then run the job again."
    else:
        action = "Open the job for details, then run it again."
    return Notice(
        NoticeKind.job_failed,
        f"step:{step.id}",
        now,
        _title("Job failed: ", sentence(job)),
        f"{step.source.value.capitalize()}: {_REASONS[kind]}. {action}",
        f"/jobs/{job.id}",
    )


def job_finished(job: Job, settings: ScanSettings, now: datetime) -> Notice | None:
    """Tell of the end of a long job. Failures were told by their steps, cancelling by the user."""
    if job.state not in (JobState.succeeded, JobState.partial):
        return None
    if any(step.state is JobState.failed for step in job.steps):
        return None
    started = min((step.started_at for step in job.steps if step.started_at), default=now)
    took = now - started
    if took < timedelta(minutes=settings.notify_long_job_minutes):
        return None
    how = "Succeeded" if job.state is JobState.succeeded else "Finished with something missing"
    return Notice(
        NoticeKind.job_finished,
        f"job:{job.id}",
        now,
        _title("Job finished: ", sentence(job)),
        f"{how} after {_duration(took)}.",
        f"/jobs/{job.id}",
        silent=True,
    )


def login_lost(authorized: datetime, now: datetime) -> Notice:
    """Tell that Spotify refused to renew the login made at *authorized*."""
    return Notice(
        NoticeKind.login_lost,
        f"login:{authorized.isoformat()}",
        now,
        "Spotify login needed",
        "Spotify refused to renew the login. Scans that need it fail until you log in again "
        "on the Settings page.",
        "/settings",
    )


def build_failed(now: datetime) -> Notice:
    return Notice(
        NoticeKind.build_failed,
        f"build:{now.isoformat()}",
        now,
        "Catalog build failed",
        "The catalog is behind what is stored. See the worker log, then build it again on the "
        "Settings page.",
        "/settings",
    )


def reparse_failed(now: datetime) -> Notice:
    return Notice(
        NoticeKind.reparse_failed,
        f"reparse:{now.isoformat()}",
        now,
        "Parsing stored responses failed",
        "See the worker log, then start it again on the Settings page.",
        "/settings",
    )


def test_notice(now: datetime) -> Notice:
    return Notice(
        NoticeKind.test,
        f"test:{uuid4().hex}",
        now,
        "Test message from uyecat",
        "Notifications work.",
        "/settings",
    )


def _title(prefix: str, rest: str) -> str:
    """Join them into one line that the service takes."""
    title = " ".join(f"{prefix}{rest}".split())
    title = "".join(char for char in title if char.isprintable())
    return title if len(title) <= _LONGEST_TITLE else f"{title[: _LONGEST_TITLE - 1]}…"


def _duration(took: timedelta) -> str:
    hours, minutes = divmod(int(took.total_seconds()) // 60, 60)
    if hours >= 48:  # noqa: PLR2004 - from two days on, hours say little
        return f"{hours // 24} days"
    return f"{hours} h {minutes} min" if hours else f"{minutes} min"
