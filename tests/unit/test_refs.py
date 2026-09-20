import pytest

from spotify_scraper.domain.errors import InvalidArtistRefError
from spotify_scraper.infrastructure.spotify.refs import parse_artist_ref

ARTIST_ID = "4Z8W4fKeB5YxbusRsdQVPb"


@pytest.mark.parametrize(
    "value",
    [
        ARTIST_ID,
        f"  {ARTIST_ID}  ",
        f"spotify:artist:{ARTIST_ID}",
        f"https://open.spotify.com/artist/{ARTIST_ID}",
        f"http://open.spotify.com/artist/{ARTIST_ID}",
        f"https://open.spotify.com/artist/{ARTIST_ID}?si=abc123",
        f"https://open.spotify.com/intl-de/artist/{ARTIST_ID}",
    ],
)
def test_recognised_references_resolve_to_the_id(value: str) -> None:
    assert parse_artist_ref(value).artist_id == ARTIST_ID


@pytest.mark.parametrize("value", ["Radiohead", "Sigur Rós", "spotify:album:" + ARTIST_ID])
def test_other_input_becomes_a_search_query(value: str) -> None:
    reference = parse_artist_ref(value)
    assert reference.artist_id is None
    assert reference.query == value


def test_blank_reference_is_rejected() -> None:
    with pytest.raises(InvalidArtistRefError):
        parse_artist_ref("   ")
