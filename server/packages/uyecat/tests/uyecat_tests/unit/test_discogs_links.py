import pytest

from uyecat.domain.discogs import (
    DiscogsTarget,
    parse_discogs_url,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("https://www.discogs.com/artist/42-Burial-2", (DiscogsTarget.artist, 42)),
        (" discogs.com/label/9 ", (DiscogsTarget.label, 9)),
        ("https://www.discogs.com/ru/artist/42", (DiscogsTarget.artist, 42)),
        ("https://www.discogs.com/pt_BR/label/9-Hyperdub?page=2", (DiscogsTarget.label, 9)),
        ("https://www.discogs.com/release/5-Untrue", None),
        ("https://example.org/www.discogs.com/artist/42", None),
        ("42", None),
        ("Discogs", None),
    ],
)
def test_the_link_of_a_page_names_its_artist_or_label(
    text: str, expected: tuple[DiscogsTarget, int] | None
) -> None:
    assert parse_discogs_url(text) == expected
