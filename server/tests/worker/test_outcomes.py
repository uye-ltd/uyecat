"""What the end of a slice means for its step."""

from datetime import timedelta

import pytest

from tests.jobs.fakes import (
    NOW,
)
from tests.worker.fakes import (
    report,
)
from uyecat.app.scrape_discogs import (
    DiscogsReport,
)
from uyecat.app.stop import (
    StopReason,
)
from uyecat.domain.errors import (
    ArtistNotFoundError,
    DatabaseUnavailableError,
    NotAuthorizedError,
    QuotaExhaustedError,
    ScraperError,
)
from uyecat.domain.models import (
    TaskStatus,
)
from uyecat.infra.discogs.errors import (
    DiscogsApiError,
)
from uyecat.infra.spotify.errors import (
    SpotifyApiError,
    SpotifyUndocumentedError,
)
from uyemanager.jobs.errors import (
    NOTHING_NEW,
)
from uyemanager.jobs.transitions import (
    Outcome,
    Result,
)
from uyemanager.worker.outcomes import (
    SHORTEST_QUOTA_WAIT,
    outcome_of_error,
    outcome_of_report,
)

LATER = NOW + timedelta(hours=20)
PARTIAL, FAILED = TaskStatus.partial, TaskStatus.failed
GREW = {"releases": 3, "requests": 9}


@pytest.mark.parametrize(
    ("ended", "expected"),
    [
        (report(), Outcome(Result.succeeded)),
        (report(FAILED, error="gone"), Outcome(Result.failed, "gone")),
        (report(FAILED, error="503", transient=True), Outcome(Result.retry, "503")),
        # It has seen everything, and something is missing for good.
        (report(PARTIAL, error="2 releases failed"), Outcome(Result.partial, "2 releases failed")),
        (
            report(PARTIAL, stop_reason=StopReason.budget, counters=GREW),
            Outcome(Result.unfinished),
        ),
        (report(PARTIAL, stop_reason=StopReason.interrupted), Outcome(Result.unfinished)),
    ],
)
def test_a_report_says_how_the_slice_ended(ended: DiscogsReport, expected: Outcome) -> None:
    assert outcome_of_report(ended, {}, resets_at=None, now=NOW) == expected


def test_a_slice_without_a_result_is_not_repeated_for_ever() -> None:
    ended = report(
        PARTIAL, stop_reason=StopReason.budget, counters={"releases": 3, "requests": 209}
    )

    outcome = outcome_of_report(ended, GREW, resets_at=None, now=NOW)

    assert outcome == Outcome(Result.retry, NOTHING_NEW)


@pytest.mark.parametrize("reason", [StopReason.quota, StopReason.interrupted])
def test_a_spent_quota_is_waited_for_also_after_a_stop(reason: StopReason) -> None:
    ended = report(PARTIAL, stop_reason=reason, error="spent")

    outcome = outcome_of_report(ended, {}, resets_at=LATER, now=NOW)

    assert outcome == Outcome(Result.quota, "spent", LATER)


def test_a_quota_that_is_back_by_now_is_not_asked_again_at_once() -> None:
    outcome = outcome_of_error(QuotaExhaustedError("spent", resets_at=NOW), NOW)

    assert outcome == Outcome(Result.quota, "spent", NOW + SHORTEST_QUOTA_WAIT)


@pytest.mark.parametrize(
    ("error", "result"),
    [
        (DatabaseUnavailableError("away"), Result.retry),
        (SpotifyApiError(0, "/me", "no answer"), Result.retry),
        (DiscogsApiError(502, "/artists/1", "bad gateway"), Result.retry),
        (DiscogsApiError(400, "/artists/1", "bad request"), Result.failed),
        (NotAuthorizedError("log in first"), Result.failed),
        (ArtistNotFoundError("nobody"), Result.failed),
        (SpotifyUndocumentedError("label search is off"), Result.failed),
    ],
)
def test_only_what_may_pass_is_tried_again(error: ScraperError, result: Result) -> None:
    assert outcome_of_error(error, NOW) == Outcome(result, str(error))


def test_an_unexpected_error_is_tried_again_and_named_without_its_text() -> None:
    outcome = outcome_of_error(ValueError("Aphex Twin (stored)"), NOW)

    assert outcome.result is Result.retry
    assert "ValueError" in (outcome.error or "")
    assert "Aphex" not in (outcome.error or "")
