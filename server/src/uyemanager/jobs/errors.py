"""What went wrong with a step, as a kind a client can put in its own words. Pure.

A step keeps the text of its error only, so the kind is read from it: from the status that begins
the errors of the sources and from the sentences of our own. The text stays the detail.
"""

import re
from enum import StrEnum
from typing import Final

from uyemanager.jobs.transitions import (
    EARLIER_STEP_FAILED,
)

WORKER_LOST: Final = "the worker stopped without a word"
NOTHING_NEW: Final = "all requests of a slice were spent without a result"


class StepErrorKind(StrEnum):
    # No answer at all.
    unreachable = "unreachable"
    # The source answered with a fault of its own, or with something unreadable.
    source_error = "source_error"
    quota = "quota"
    # No login or token, or the source does not take it.
    login = "login"
    not_found = "not_found"
    playlists_unread = "playlists_unread"
    worker_lost = "worker_lost"
    no_progress = "no_progress"
    earlier_step = "earlier_step"
    # A fault of this application; only the log says more.
    unexpected = "unexpected"
    other = "other"


# In this order: the text of an outer error may quote the one inside it.
_PATTERNS: Final = tuple(
    (re.compile(pattern), kind)
    for pattern, kind in (
        (re.escape(WORKER_LOST), StepErrorKind.worker_lost),
        (re.escape(NOTHING_NEW), StepErrorKind.no_progress),
        (re.escape(EARLIER_STEP_FAILED), StepErrorKind.earlier_step),
        (r"^unexpected \w+$", StepErrorKind.unexpected),
        (r"playlist\(s\) could not be read", StepErrorKind.playlists_unread),
        (r"transport retries exhausted", StepErrorKind.unreachable),
        (r"(^|: )429 |rate limited", StepErrorKind.quota),
        (r"(^|: )40[13] ", StepErrorKind.login),
        (r"not logged in|missing scope|credentials are missing", StepErrorKind.login),
        (r"no access token|no token|need a token", StepErrorKind.login),
        # Spotify refused to renew the login.
        (r"token request rejected", StepErrorKind.login),
        (r"(^|: )404 ", StepErrorKind.not_found),
        (
            r"(^|: )5\d\d |malformed JSON body|expected a JSON object",
            StepErrorKind.source_error,
        ),
    )
)


def error_kind(message: str) -> StepErrorKind:
    """Say what kind of failure the stored text of a step is about."""
    return next(
        (kind for pattern, kind in _PATTERNS if pattern.search(message)), StepErrorKind.other
    )
