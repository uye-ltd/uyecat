import re

from uyecat.domain.errors import (
    InvalidArtistRefError,
)
from uyecat.domain.models import (
    ArtistReference,
)

_ID = r"([A-Za-z0-9]{22})"
# The scheme is optional: browsers and chat clients drop it when a link is copied.
_SITE = r"^(?i:(?:https?://)?open\.spotify\.com)/(?:intl-[a-zA-Z-]+/)?(?:embed/)?"
_ID_RE = re.compile(rf"^{_ID}$")
_URI_RE = re.compile(rf"^spotify:artist:{_ID}$")
_URL_RE = re.compile(rf"{_SITE}artist/{_ID}\b")
_PLAYLIST_URI_RE = re.compile(rf"^spotify:playlist:{_ID}$")
_PLAYLIST_URL_RE = re.compile(rf"{_SITE}playlist/{_ID}\b")
# What is plainly a link or a URI, and so never the name of an artist.
_LINK_RE = re.compile(r"^(?:https?://|open\.spotify\.com/|spotify:[a-z]+:)", re.IGNORECASE)


def parse_artist_ref(value: str) -> ArtistReference:
    """Interpret a CLI argument as a Spotify ID, URI, open.spotify.com URL or artist name."""
    candidate = value.strip()
    if not candidate:
        raise InvalidArtistRefError("artist reference must not be empty")

    if _ID_RE.match(candidate):
        return ArtistReference(artist_id=candidate)
    for pattern in (_URI_RE, _URL_RE):
        if match := pattern.match(candidate):
            return ArtistReference(artist_id=match.group(1))
    if _LINK_RE.match(candidate):
        raise InvalidArtistRefError(f"{value!r} is not an artist ID, URI, URL or name")
    return ArtistReference(query=candidate)


def parse_playlist_ref(value: str) -> str:
    """Interpret a CLI argument as a playlist ID, URI or open.spotify.com URL."""
    candidate = value.strip()
    if not candidate:
        raise InvalidArtistRefError("playlist reference must not be empty")
    if _ID_RE.match(candidate):
        return candidate
    for pattern in (_PLAYLIST_URI_RE, _PLAYLIST_URL_RE):
        if match := pattern.match(candidate):
            return match.group(1)
    raise InvalidArtistRefError(f"{value!r} is not a playlist ID, URI or URL")
