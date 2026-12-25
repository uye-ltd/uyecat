"""When a repeated job runs next. Pure, in UTC."""

import calendar
from datetime import UTC, datetime, timedelta

from uyemanager.jobs.models import (
    Repeat,
)

_STEPS = {Repeat.day: timedelta(days=1), Repeat.week: timedelta(weeks=1)}
_MONTHS_A_YEAR = 12


def next_run(anchor: datetime, every: Repeat, after: datetime) -> datetime:
    """Return the first date later than *after*, counted from *anchor*.

    Counting from the anchor and not from the last run keeps the hour, and the last day of the
    month after a short one. It also makes one run of all those missed while nothing ran.
    """
    anchor, after = anchor.astimezone(UTC), after.astimezone(UTC)
    if step := _STEPS.get(every):
        return anchor + step * max(1, (after - anchor) // step + 1)
    months = (after.year - anchor.year) * _MONTHS_A_YEAR + after.month - anchor.month
    due = _months_later(anchor, max(1, months))
    return due if due > after else _months_later(anchor, months + 1)


def _months_later(anchor: datetime, months: int) -> datetime:
    years, month = divmod(anchor.month - 1 + months, _MONTHS_A_YEAR)
    year = anchor.year + years
    day = min(anchor.day, calendar.monthrange(year, month + 1)[1])
    return anchor.replace(year=year, month=month + 1, day=day)
