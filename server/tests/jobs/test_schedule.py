"""When a repeated job runs next."""

from datetime import UTC, datetime, timedelta, timezone

import pytest

from uyemanager.jobs.models import (
    Repeat,
)
from uyemanager.jobs.schedule import (
    next_run,
)


def at(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


@pytest.mark.parametrize(
    ("anchor", "every", "after", "expected"),
    [
        ("2026-03-01T08:00", Repeat.day, "2026-03-01T09:00", "2026-03-02T08:00"),
        ("2026-03-01T08:00", Repeat.week, "2026-03-01T08:00", "2026-03-08T08:00"),
        # A run that took more than a week, or a worker that was off for three.
        ("2026-03-01T08:00", Repeat.week, "2026-03-24T00:00", "2026-03-29T08:00"),
        ("2026-03-01T08:00", Repeat.week, "2026-03-08T08:00", "2026-03-15T08:00"),
        ("2026-01-31T08:00", Repeat.month, "2026-01-31T09:00", "2026-02-28T08:00"),
        ("2026-01-31T08:00", Repeat.month, "2026-02-28T09:00", "2026-03-31T08:00"),
        ("2026-01-31T08:00", Repeat.month, "2026-04-01T00:00", "2026-04-30T08:00"),
        ("2028-01-31T08:00", Repeat.month, "2028-02-01T00:00", "2028-02-29T08:00"),
        ("2026-11-30T23:30", Repeat.month, "2026-12-30T23:30", "2027-01-30T23:30"),
        ("2026-12-15T08:00", Repeat.month, "2026-12-15T08:00", "2027-01-15T08:00"),
        ("2026-01-10T08:00", Repeat.month, "2028-03-10T07:59", "2028-03-10T08:00"),
        # Never the anchor itself, though it is ahead.
        ("2026-03-05T08:00", Repeat.month, "2026-03-01T00:00", "2026-04-05T08:00"),
    ],
)
def test_the_next_run_is_counted_from_the_anchor(
    anchor: str, every: Repeat, after: str, expected: str
) -> None:
    assert next_run(at(anchor), every, at(after)) == at(expected)


def test_the_month_is_the_one_in_utc() -> None:
    moscow = timezone(timedelta(hours=3))
    anchor = datetime(2026, 2, 1, 1, 0, tzinfo=moscow)  # January 31, 22:00 UTC

    assert next_run(anchor, Repeat.month, anchor) == at("2026-02-28T22:00")
