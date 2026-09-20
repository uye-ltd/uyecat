import re
from dataclasses import dataclass

from spotify_scraper.domain.errors import InvalidArtistRefError

_ID = r"[A-Za-z0-9]{22}"
_ID_RE = re.compile(rf"^{_ID}$")
_URI_RE = re.compile(rf"^spotify:artist:({_ID})$")
_URL_RE = re.compile(rf"^https?://open\.spotify\.com/(?:intl-[a-zA-Z-]+/)?artist/({_ID})")
_PLAYLIST_URI_RE = re.compile(rf"^spotify:playlist:({_ID})$")
_PLAYLIST_URL_RE = re.compile(
    rf"^https?://open\.spotify\.com/(?:intl-[a-zA-Z-]+/)?playlist/({_ID})"
)


@dataclass(frozen=True, slots=True)
class ArtistReference:
    """Either a resolved Spotify ID or a free-text name to search for."""

    artist_id: str | None = None
    query: str | None = None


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
