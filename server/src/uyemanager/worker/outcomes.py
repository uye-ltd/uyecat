"""What the end of a slice means for its step. Pure."""

from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Final

from uyecat.app.stop import (
    StopReason,
)
from uyecat.app.tasks import (
    REQUESTS,
    describe_safely,
    is_record_count,
)
from uyecat.domain.errors import (
    QuotaExhaustedError,
    ScraperError,
)
from uyecat.domain.models import (
    TaskStatus,
)
from uyemanager.app.resume import (
    ResumeReport,
)
from uyemanager.jobs.transitions import (
    Outcome,
    Result,
)

# A refusal without a time, or with one that is over by now, must not be answered by asking again
# at once.
SHORTEST_QUOTA_WAIT: Final = timedelta(minutes=5)
NOTHING_NEW: Final = "all requests of a slice were spent without a result"


def outcome_of_report(
    report: ResumeReport, before: Mapping[str, int], *, resets_at: datetime | None, now: datetime
) -> Outcome:
    """Read the report of a use case. *before* are the counters its task had until then."""
    if report.status is TaskStatus.succeeded:
        return Outcome(Result.succeeded)
    if report.status is TaskStatus.failed:
        return Outcome(Result.retry if report.transient else Result.failed, report.error)
    if resets_at is not None:
        # Before the reason: the first one stays, and a pause may have been asked for earlier.
        return _quota(report.error, resets_at, now)
    if report.stop_reason is None:
        return Outcome(Result.partial, report.error)
    if report.stop_reason is StopReason.budget and _records(report.counters) == _records(before):
        # It would go on like that for ever. As a failure it is tried only a few times.
        return Outcome(Result.retry, report.error or NOTHING_NEW)
    return Outcome(Result.unfinished, report.error)


def outcome_of_error(exc: Exception, now: datetime) -> Outcome:
    """Read an error that came out of a use case, or kept it from starting.

    What is not ours, a deadlock or a bug, is tried again: the attempts are few, and the first kind
    passes.
    """
    if isinstance(exc, QuotaExhaustedError):
        return _quota(str(exc), exc.resets_at, now)
    permanent = isinstance(exc, ScraperError) and not exc.transient
    return Outcome(Result.failed if permanent else Result.retry, describe_safely(exc))


def _quota(error: str | None, resets_at: datetime, now: datetime) -> Outcome:
    return Outcome(Result.quota, error, max(resets_at, now + SHORTEST_QUOTA_WAIT))


def _records(counters: Mapping[str, int]) -> int:
    """Everything stored so far, in one number, which only grows."""
    return sum(n for key, n in counters.items() if is_record_count(key) and key != REQUESTS)
