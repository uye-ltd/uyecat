import pytest

from uyecat.domain.errors import (
    InvalidArtistRefError,
)
from uyecat.infra.spotify.refs import (
    parse_artist_ref,
    parse_playlist_ref,
)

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
        f"open.spotify.com/artist/{ARTIST_ID}?si=abc123",
        f"https://open.spotify.com/embed/artist/{ARTIST_ID}?utm_source=generator",
        f"open.spotify.com/intl-de/embed/artist/{ARTIST_ID}/",
        f"HTTPS://Open.Spotify.com/artist/{ARTIST_ID}",
    ],
)
def test_recognised_references_resolve_to_the_id(value: str) -> None:
    assert parse_artist_ref(value).artist_id == ARTIST_ID


@pytest.mark.parametrize("value", ["Radiohead", "Sigur Rós", "Spotify", "AC/DC", "www.example"])
def test_other_input_becomes_a_search_query(value: str) -> None:
    reference = parse_artist_ref(value)
    assert reference.artist_id is None
    assert reference.query == value


@pytest.mark.parametrize(
    "value",
    [
        f"spotify:album:{ARTIST_ID}",
        "spotify:artist:short",
        f"https://open.spotify.com/album/{ARTIST_ID}",
        f"open.spotify.com/embed/track/{ARTIST_ID}",
        "https://open.spotify.com/artist/short",
        f"https://open.spotify.com/artist/{ARTIST_ID}0",
        "https://spotify.link/AbCdEf",
        "https://www.discogs.com/artist/3840-Radiohead",
    ],
)
def test_a_link_that_names_no_artist_is_not_searched_for(value: str) -> None:
    with pytest.raises(InvalidArtistRefError, match="not an artist"):
        parse_artist_ref(value)


def test_playlist_links_are_read_the_same_way() -> None:
    for link in (
        f"https://open.spotify.com/playlist/{ARTIST_ID}?si=abc",
        f"open.spotify.com/playlist/{ARTIST_ID}",
        f"https://open.spotify.com/embed/playlist/{ARTIST_ID}",
    ):
        assert parse_playlist_ref(link) == ARTIST_ID
    with pytest.raises(InvalidArtistRefError):
        parse_playlist_ref(f"https://open.spotify.com/album/{ARTIST_ID}")


def test_blank_reference_is_rejected() -> None:
    with pytest.raises(InvalidArtistRefError):
        parse_artist_ref("   ")
