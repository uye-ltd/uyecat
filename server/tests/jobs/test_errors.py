"""The kind read from the text of an error, as the errors of the sources write it."""

import pytest

from uyecat.domain.errors import (
    ScraperError,
)
from uyecat.infra.discogs.errors import (
    DiscogsApiError,
)
from uyecat.infra.spotify.errors import (
    SpotifyApiError,
    SpotifyAuthError,
)
from uyemanager.jobs.errors import (
    NOTHING_NEW,
    WORKER_LOST,
    StepErrorKind,
    error_kind,
)
from uyemanager.jobs.transitions import (
    EARLIER_STEP_FAILED,
)


@pytest.mark.parametrize(
    ("error", "kind"),
    [
        (SpotifyApiError(0, "transport retries exhausted: ConnectError", "/albums"), "unreachable"),
        (SpotifyApiError(503, "Service unavailable", "/albums"), "source_error"),
        (DiscogsApiError(200, "malformed JSON body", "/releases/1"), "source_error"),
        (DiscogsApiError(429, "Too many requests", "/releases/1"), "quota"),
        (DiscogsApiError(401, "Invalid consumer token", "/releases/1"), "login"),
        (SpotifyAuthError("not logged in; run `uyecat auth login`"), "login"),
        (SpotifyApiError(404, "Non existing id", "/artists/x"), "not_found"),
        (ScraperError("2 playlist(s) could not be read; last: 503 /x: no"), "playlists_unread"),
        (ScraperError(WORKER_LOST), "worker_lost"),
        (ScraperError(NOTHING_NEW), "no_progress"),
        (ScraperError(EARLIER_STEP_FAILED), "earlier_step"),
        (ScraperError("unexpected KeyError"), "unexpected"),
        (ScraperError("the account has no page"), "other"),
    ],
)
def test_the_kind_of_an_error(error: ScraperError, kind: str) -> None:
    assert error_kind(str(error)) is StepErrorKind(kind)
