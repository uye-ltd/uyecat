"""Parsing the stored responses again: what is remembered of it. Pure.

A request of the user that a worker carries out. It asks no source. One runs at a time, and the
record holds its lease like that of a catalog build.
"""

from dataclasses import dataclass, replace
from datetime import datetime


@dataclass(frozen=True, slots=True)
class ReparseRecord:
    requested_at: datetime | None = None
    # Set while a worker reads.
    lease_owner: str | None = None
    heartbeat_at: datetime | None = None
    # Of the last run, going on or over.
    started_at: datetime | None = None
    finished_at: datetime | None = None
    error: str | None = None
    # Stored responses read, and how many there were when the run began.
    done: int = 0
    total: int | None = None

    @property
    def under_way(self) -> bool:
        return self.requested_at is not None or self.lease_owner is not None


def request(record: ReparseRecord, now: datetime) -> ReparseRecord:
    """Ask for a run. While one is asked for or going on, nothing changes."""
    return record if record.under_way else replace(record, requested_at=now)


def start(record: ReparseRecord, owner: str, now: datetime) -> ReparseRecord:
    return replace(
        record,
        lease_owner=owner,
        heartbeat_at=now,
        started_at=now,
        done=0,
        total=None,
    )


def end(record: ReparseRecord, now: datetime, error: str | None = None) -> ReparseRecord:
    """Note how a run went. That answers the request, also with an error."""
    return replace(
        record,
        requested_at=None,
        lease_owner=None,
        heartbeat_at=None,
        finished_at=now,
        error=error,
    )


def give_back(record: ReparseRecord) -> ReparseRecord:
    """Leave a run that was stopped to the next worker, which starts it over."""
    return replace(record, lease_owner=None, heartbeat_at=None)
