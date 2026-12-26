"""Scan settings the user can change while the worker runs. Pure.

The database holds only what differs from the defaults written here.
"""

from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from uyecat.domain.models import (
    TaskSource,
)
from uyemanager.jobs.models import (
    JobError,
)


class InvalidSettingError(JobError):
    """No such setting, or not a value it takes."""


class ScanSettings(BaseModel):
    """Every field is documented for the settings page, which is made from the schema."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    spotify_daily_ceiling: int | None = Field(
        default=3000,
        ge=1,
        description="Requests large jobs may send to Spotify in 24 hours; empty means no limit",
    )
    discogs_daily_ceiling: int | None = Field(
        default=None,
        ge=1,
        description="Requests large jobs may send to Discogs in 24 hours; empty means no limit",
    )
    bandcamp_daily_ceiling: int | None = Field(
        default=None,
        ge=1,
        description="Requests large jobs may send to Bandcamp in 24 hours; empty means no limit",
    )
    large_job_requests: int = Field(
        default=300, ge=1, description="A step that takes more requests than this is a large one"
    )
    slice_requests: int = Field(
        default=200, ge=1, description="Requests a step may send before others get a turn"
    )
    stale_after_days: int = Field(
        default=30,
        ge=0,
        description="An artist walked in the last days is passed over when a list is collected",
    )
    catalog_max_age_hours: int = Field(
        default=24, ge=1, description="The catalog is rebuilt at least this often while jobs run"
    )

    notify_failures: bool = Field(
        default=True, description="Send a message when a job, a build or a reparse has failed"
    )
    notify_finished: bool = Field(
        default=True, description="Send a silent message when a long job has finished"
    )
    notify_login: bool = Field(
        default=True, description="Send a message when Spotify refuses to renew the login"
    )
    notify_long_job_minutes: int = Field(
        default=30, ge=0, description="A job that ran at least this long is a long one"
    )

    def daily_ceiling(self, source: TaskSource) -> int | None:
        return {
            TaskSource.spotify: self.spotify_daily_ceiling,
            TaskSource.discogs: self.discogs_daily_ceiling,
            TaskSource.bandcamp: self.bandcamp_daily_ceiling,
        }.get(source)


def read_settings(stored: Mapping[str, Any]) -> ScanSettings:
    """Apply what is stored to the defaults. A setting that is gone or no longer fits is dropped."""
    try:
        return ScanSettings.model_validate(stored)
    except ValidationError as exc:
        unfit = {error["loc"][0] for error in exc.errors()}
        return ScanSettings.model_validate({k: v for k, v in stored.items() if k not in unfit})


def change_settings(current: ScanSettings, changes: Mapping[str, Any]) -> ScanSettings:
    if unknown := changes.keys() - ScanSettings.model_fields.keys():
        raise InvalidSettingError(f"no such setting: {', '.join(sorted(unknown))}")
    try:
        return ScanSettings.model_validate(current.model_dump() | dict(changes))
    except ValidationError as exc:
        problems = "; ".join(f"{error['loc'][0]}: {error['msg']}" for error in exc.errors())
        raise InvalidSettingError(problems) from exc
