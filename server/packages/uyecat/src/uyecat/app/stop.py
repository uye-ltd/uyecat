"""Cooperative stopping, so a sweep too large for one run ends on a boundary it chose.

A run against a rate-limited API is never guaranteed to finish: the quota runs out, the
user presses Ctrl-C, or the run was deliberately given a budget. None of those are
failures — the work already committed is good and re-running continues from it. What must
not happen is a stop in the middle of a unit of work, leaving a half-written playlist, or
a process that dies without recording the outcome on its task.

So stopping is a request, not an exception: something sets a reason, the use case notices
it at the next safe boundary, and finishes the task with ``partial``.
"""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

import structlog

from uyecat.domain.ports import (
    RequestMeter,
)

log = structlog.get_logger(__name__)

# One bad item is stepped over; this many in a row means the network or the login failed.
MAX_CONSECUTIVE_FAILURES = 5


class StopReason(StrEnum):
    """Why a run ended before it ran out of work."""

    interrupted = "interrupted"
    quota = "quota"
    budget = "budget"

    @property
    def hint(self) -> str:
        """What happened. How to go on depends on the command, so its output says that."""
        return _HINTS[self]


_HINTS: dict[StopReason, str] = {
    StopReason.interrupted: "stopped on request",
    StopReason.quota: "the app's Spotify quota looks spent; wait until it resets",
    StopReason.budget: "run budget spent",
}


@dataclass(frozen=True, slots=True)
class RunLimits:
    """How much one run may spend. ``None`` means no ceiling."""

    max_units: int | None = None
    max_requests: int | None = None

    @property
    def empty(self) -> bool:
        return self.max_units is None and self.max_requests is None


NO_LIMITS = RunLimits()


class StopController:
    """Carries a stop request from whoever noticed to whoever can act on it.

    Budgets are checked here rather than raised from deep inside the client, so a limit
    can only take effect between units of work and never truncates one.
    """

    def __init__(
        self,
        limits: RunLimits = NO_LIMITS,
        *,
        meter: RequestMeter | None = None,
    ) -> None:
        self._limits = limits
        self._meter = meter
        self._reason: StopReason | None = None
        self._units = 0
        self._resets_at: datetime | None = None

    def request(self, reason: StopReason, *, resets_at: datetime | None = None) -> None:
        """Ask the run to stop. The first reason wins: it is the one that actually applies.

        *resets_at* is when a source that refused will answer again, whoever asked first.
        """
        self._resets_at = resets_at or self._resets_at
        if self._reason is not None:
            return
        self._reason = reason
        log.info("stop requested", reason=reason.value)

    def note_unit(self, count: int = 1) -> None:
        """Record finished units of work — playlists swept, artists deepened."""
        self._units += count

    def check(self) -> StopReason | None:
        """Report the reason to stop now, if there is one. Safe to call on every boundary."""
        if self._reason is None and self._over_budget():
            self.request(StopReason.budget)
        return self._reason

    def check_after(self, *, progressed: bool) -> StopReason | None:
        """Report the reason to stop, letting a budget pay for one step of real work first.

        Finding out what to fetch costs requests too. A budget smaller than that would
        otherwise be spent the same way by every run, and none would get anywhere. A budget let
        pass is not recorded as the reason, or it would hide a signal that comes after it.
        """
        return self.check() if progressed else self._reason

    @property
    def resets_at(self) -> datetime | None:
        """When to go on after a quota refusal, if there was one."""
        return self._resets_at

    @property
    def units(self) -> int:
        return self._units

    @property
    def requests(self) -> int:
        return self._meter.request_count if self._meter else 0

    def _over_budget(self) -> bool:
        if self._limits.max_units is not None and self._units >= self._limits.max_units:
            return True
        return (
            self._limits.max_requests is not None
            and self._meter is not None
            and self._meter.request_count >= self._limits.max_requests
        )
