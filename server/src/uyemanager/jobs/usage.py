"""How much of the daily ceiling large steps have left. Pure.

Spotify does not say how much it allows, only that it was too much. The ceiling keeps large jobs
from using up what small ones and the CLI need.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta

WINDOW = timedelta(hours=24)
_HOUR = timedelta(hours=1)


@dataclass(frozen=True, slots=True)
class Allowance:
    """*frees_at* is set when there is too little left to go on."""

    left: int | None
    frees_at: datetime | None = None


def hour_of(moment: datetime) -> datetime:
    return moment.replace(minute=0, second=0, microsecond=0)


def window_start(now: datetime) -> datetime:
    """Return the first hour that counts: all of it, though only a part is in the window."""
    return hour_of(now - WINDOW)


def allowance(
    ceiling: int | None, spent: Mapping[datetime, int], now: datetime, *, needed: int
) -> Allowance:
    """Compare requests by hour with the ceiling.

    *needed* is a slice. A smaller remainder is not handed out, or a step would go on by a few
    requests with every hour that leaves the window.
    """
    if ceiling is None:
        return Allowance(None)
    counted = {hour: count for hour, count in spent.items() if hour >= window_start(now)}
    left = ceiling - sum(counted.values())
    if left >= min(needed, ceiling):
        return Allowance(left)
    regained = left
    for hour in sorted(counted):
        regained += counted[hour]
        if regained >= min(needed, ceiling):
            return Allowance(max(0, left), hour + _HOUR + WINDOW)
    raise AssertionError("an empty window leaves the whole ceiling")  # pragma: no cover
