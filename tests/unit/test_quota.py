"""Filing a refusal: which part of the API it belongs to, and how it reads back."""

from datetime import UTC, datetime, timedelta

import pytest

from spotify_scraper.application.quota import UNKNOWN_GROUP, QuotaView, endpoint_group
from spotify_scraper.domain.models import RateLimit

NOW = datetime(2026, 9, 21, 1, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("endpoint", "expected"),
    [
        ("/me/playlists", "me"),
        ("/me/tracks", "me"),
        ("/search", "search"),
        ("/artists/4Z8W4fKeB5YxbusRsdQVPb", "artists"),
        ("/artists/4Z8W4fKeB5YxbusRsdQVPb/albums", "artists"),
        ("/playlists/abc/items", "playlists"),
        ("/albums", "albums"),
        ("albums/abc", "albums"),
        ("/search?q=label%3A%22Warp%22", "search"),
    ],
)
def test_an_endpoint_is_filed_under_its_first_segment(endpoint: str, expected: str) -> None:
    """One 429 says nothing about the other groups, so they are kept apart."""
    assert endpoint_group(endpoint) == expected


@pytest.mark.parametrize("endpoint", ["", "/", "///"])
def test_a_pathless_endpoint_is_unknown(endpoint: str) -> None:
    assert endpoint_group(endpoint) == UNKNOWN_GROUP


def limit(group: str, resets_at: datetime) -> RateLimit:
    return RateLimit(
        endpoint_group=group,
        endpoint=f"/{group}/x",
        resets_at=resets_at,
        observed_at=NOW - timedelta(minutes=5),
    )


def test_only_unexpired_groups_count_as_blocked() -> None:
    view = QuotaView(
        limits=(
            limit("me", NOW + timedelta(minutes=40)),
            limit("search", NOW - timedelta(hours=3)),
        ),
        now=NOW,
    )

    assert [entry.endpoint_group for entry in view.blocked] == ["me"]


def test_an_expired_observation_is_reported_as_clear() -> None:
    """It is kept rather than deleted: knowing a group was refused is still information."""
    view = QuotaView(limits=(limit("search", NOW - timedelta(hours=3)),), now=NOW)

    assert view.as_dict()["search"] == {
        "blocked": False,
        "resets_at": (NOW - timedelta(hours=3)).isoformat(),
        "endpoint": "/search/x",
    }


def test_nothing_observed_is_nothing_blocked() -> None:
    view = QuotaView(limits=(), now=NOW)

    assert view.blocked == ()
    assert view.as_dict() == {}
