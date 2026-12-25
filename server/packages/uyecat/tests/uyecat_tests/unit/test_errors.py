import pytest

from uyecat.domain.errors import (
    DatabaseUnavailableError,
    NotAuthorizedError,
    ScraperError,
)
from uyecat.infra.bandcamp.errors import (
    BandcampHttpError,
)
from uyecat.infra.discogs.errors import (
    DiscogsApiError,
    DiscogsNotFoundError,
)
from uyecat.infra.spotify.errors import (
    SpotifyApiError,
    SpotifyEndpointRetiredError,
)


@pytest.mark.parametrize(
    ("error", "transient"),
    [
        (SpotifyApiError(0, "no answer", "/albums"), True),
        (SpotifyApiError(502, "bad gateway", "/albums"), True),
        (SpotifyApiError(400, "invalid id", "/albums"), False),
        (SpotifyEndpointRetiredError(403, "forbidden", "/albums"), False),
        (DiscogsApiError(500, "oops", "/releases/1"), True),
        (DiscogsNotFoundError(404, "not found", "/releases/1"), False),
        (BandcampHttpError(503, "unavailable"), True),
        (BandcampHttpError(418, "teapot"), False),
        (DatabaseUnavailableError("restarting"), True),
        (NotAuthorizedError("not logged in"), False),
        (ScraperError("anything"), False),
    ],
)
def test_only_what_may_pass_by_itself_is_transient(error: ScraperError, transient: bool) -> None:
    assert error.transient is transient
