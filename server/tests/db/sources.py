"""Spotify and Discogs in a few lines, for tests that run the whole application."""

import re
from collections import Counter
from collections.abc import Callable
from typing import Any

from uyecat_tests.factories import (
    ALBUM_ID,
    ARTIST_ID,
)
from uyecat_tests.helpers import (
    load_fixture,
)

type Reply = tuple[int, dict[str, Any]]

# More than two batches of twenty.
ALBUMS = tuple(f"album{number:017d}" for number in range(45))
DISCOGS_RELEASES = (1, 2, 3)


class Sources:
    """Answers by the path. Every request is counted; ``before`` may answer first, or wait."""

    def __init__(self) -> None:
        self.requests: Counter[str] = Counter()
        self.before: Callable[[str], Reply | None] = lambda _: None

    def spotify_requests(self) -> int:
        return sum(count for path, count in self.requests.items() if path.startswith("/v1/"))

    def get(self, path: str) -> Reply:
        self.requests[path] += 1
        if path == "/v1/search" and self.requests[path] > 1:
            return 200, {"albums": {"items": []}}  # the page after the last one
        return self.before(path) or _answer(path)


def _album(album_id: str) -> dict[str, Any]:
    album = load_fixture("album")
    return album | {"id": album_id, "name": f"Album {album_id}"}


def _listing() -> dict[str, Any]:
    page = load_fixture("artist_albums_page")
    first = page["items"][0]
    items = [first | {"id": album_id, "name": f"Album {album_id}"} for album_id in ALBUMS]
    return page | {"items": items, "total": len(items), "next": None}


def _discogs_listing() -> dict[str, Any]:
    releases = [
        {"id": number, "type": "release", "title": f"Release {number}", "role": "Main"}
        for number in DISCOGS_RELEASES
    ]
    pagination = {"page": 1, "pages": 1, "per_page": 100, "items": len(releases)}
    return {"pagination": pagination, "releases": releases}


# The first pattern that fits answers; it is given what the groups matched.
_ANSWERS: tuple[tuple[str, Callable[..., dict[str, Any]]], ...] = (
    (r"/v1/artists/([^/]+)", lambda key: load_fixture("artist") | {"id": key}),
    (r"/v1/artists/[^/]+/albums", _listing),
    (r"/v1/albums/([^/]+)", _album),
    (r"/v1/albums/[^/]+/tracks", lambda: load_fixture("album_tracks_page")),
    (
        r"/v1/tracks/([^/]+)",
        lambda key: load_fixture("track_0000000000000000000101") | {"id": key},
    ),
    (r"/v1/search", lambda: {"albums": {"total": 1, "next": None, "items": [_album(ALBUM_ID)]}}),
    (r"/v1/playlists/[^/]+", lambda: load_fixture("playlist")),
    (r"/v1/playlists/[^/]+/items", lambda: load_fixture("playlist_items")),
    (r"/v1/me", lambda: load_fixture("me")),
    (r"/v1/me/(\w+)", lambda name: load_fixture(f"me_{name}")),
    (
        r"/discogs/(?:artists|labels)/(\d+)",
        lambda number: {"id": int(number), "name": f"Number {number}"},
    ),
    (r"/discogs/(?:artists|labels)/\d+/releases", _discogs_listing),
    (
        r"/discogs/releases/(\d+)",
        lambda number: {
            "id": int(number),
            "title": f"Release {number}",
            "artists": [{"id": 42, "name": "Burial"}],
        },
    ),
)


def _answer(path: str) -> Reply:
    for pattern, body in _ANSWERS:
        if found := re.fullmatch(pattern, path):
            return 200, body(*found.groups())
    return 404, {"error": "missing"}


__all__ = ["ALBUMS", "ARTIST_ID", "DISCOGS_RELEASES", "Reply", "Sources"]
