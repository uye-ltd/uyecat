"""When the catalog is built, and what is remembered of the builds. Pure.

A build is no step of a job: no source is asked, and one build serves every job. What there is to
know of it is one record, with a lease like that of a step. Whether the catalog is behind the
sources is not in it: ``BuildStatusUseCase`` reads that from the catalog.
"""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Final

from uyemanager.app.build_catalog import (
    BuildStatus,
)

# Between builds nobody has asked for. A run started from the command line is not in the queue, and
# without a pause its every commit would be a reason to build again.
PAUSE: Final = timedelta(minutes=10)
# Of the pause after failures in a row: it grows up to a day.
_DOUBLINGS: Final = 7


@dataclass(frozen=True, slots=True)
class BuildRecord:
    """What the database remembers of the builds of the workers."""

    requested_at: datetime | None = None
    # Set while a worker builds.
    lease_owner: str | None = None
    heartbeat_at: datetime | None = None
    # Of the last build, running or over.
    started_at: datetime | None = None
    finished_at: datetime | None = None
    error: str | None = None
    # Builds in a row that failed.
    failures: int = 0

    @property
    def next_at(self) -> datetime | None:
        """Before then no build starts by itself. Longer with every failure."""
        if self.finished_at is None:
            return None
        return self.finished_at + PAUSE * (1 << min(self.failures, _DOUBLINGS))


def request(record: BuildRecord, now: datetime) -> BuildRecord:
    """Ask for a build. During one it asks for another, which sees what is stored by now."""
    return replace(record, requested_at=now)


def start(record: BuildRecord, owner: str, now: datetime) -> BuildRecord:
    return replace(record, lease_owner=owner, heartbeat_at=now, started_at=now)


def end(record: BuildRecord, now: datetime, error: str | None = None) -> BuildRecord:
    """Note how a build went. That answers the request it was started for, also with an error."""
    return replace(
        _released(record),
        requested_at=_unanswered(record),
        finished_at=now,
        error=error,
        failures=record.failures + 1 if error else 0,
    )


def give_back(record: BuildRecord) -> BuildRecord:
    """Leave a build that was stopped before its end to the next worker."""
    return _released(record)


def _released(record: BuildRecord) -> BuildRecord:
    return replace(record, lease_owner=None, heartbeat_at=None)


def _unanswered(record: BuildRecord) -> datetime | None:
    asked, started = record.requested_at, record.started_at
    return asked if asked and started and asked > started else None


def is_time(
    record: BuildRecord, status: BuildStatus, *, busy: bool, max_age: timedelta, now: datetime
) -> bool:
    """Whether to build unasked: a build is due, and the queue has nothing to run.

    A long queue would put that off for weeks, so an old catalog does not wait for its end.
    """
    if not status.due or (record.next_at and now < record.next_at):
        return False
    return not busy or status.built_at is None or now - status.built_at >= max_age
