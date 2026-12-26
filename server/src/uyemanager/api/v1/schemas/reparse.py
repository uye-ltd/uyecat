"""Parsing the stored responses again."""

from datetime import datetime
from typing import Self

from pydantic import BaseModel, Field

from uyemanager.jobs.reparse import (
    ReparseRecord,
)


class ReparseOut(BaseModel):
    requested_at: datetime | None = Field(description="Set until the run that was asked for ends")
    running_since: datetime | None
    finished_at: datetime | None = Field(description="Of the last run that has ended")
    error: str | None
    done: int = Field(description="Stored responses read, by the run on or by the last one")
    total: int | None = Field(description="How many there were when it began")

    @classmethod
    def of(cls, record: ReparseRecord) -> Self:
        return cls(
            requested_at=record.requested_at,
            running_since=record.started_at if record.lease_owner else None,
            finished_at=record.finished_at,
            error=record.error,
            done=record.done,
            total=record.total,
        )
