import pytest

from uyecat.domain.errors import (
    InvalidSourceKeyError,
)
from uyemanager.domain.catalog import (
    CatalogKind,
    CatalogSource,
    SourceKey,
)
from uyemanager.domain.source_keys import (
    format_source_key,
    parse_source_key,
    source_url,
    spellings,
)

S, D, B = CatalogSource.spotify, CatalogSource.discogs, CatalogSource.bandcamp
ARTIST, LABEL, GROUP, RELEASE = CatalogKind


@pytest.mark.parametrize(
    ("kind", "text", "expected"),
    [
        (ARTIST, "spotify:4Z8W4fKeB5YxbusRsdQVPb", SourceKey(S, "4Z8W4fKeB5YxbusRsdQVPb")),
        (ARTIST, "discogs:77", SourceKey(D, "77")),
        (ARTIST, "bandcamp:50:a guy called: gerald", SourceKey(B, "50:a guy called: gerald")),
        (LABEL, "spotify:some label", SourceKey(S, "some label")),
        (LABEL, "spotify:Sub: Label", SourceKey(S, "Sub: Label")),
        (LABEL, "bandcamp:account:50", SourceKey(B, "account:50")),
        (LABEL, "bandcamp:name:spotify:odd one", SourceKey(B, "name:spotify:odd one")),
        (GROUP, "discogs:master:5", SourceKey(D, "master:5")),
        (GROUP, "discogs:release:5", SourceKey(D, "release:5")),
        (GROUP, "bandcamp:track:5", SourceKey(B, "track:5")),
        (RELEASE, " Discogs : 5 ", SourceKey(D, "5")),
        (RELEASE, "bandcamp:album:5", SourceKey(B, "album:5")),
    ],
)
def test_a_key_is_read_after_the_first_colon(
    kind: CatalogKind, text: str, expected: SourceKey
) -> None:
    parsed = parse_source_key(kind, text)

    assert parsed == expected
    assert parse_source_key(kind, format_source_key(parsed)) == parsed


@pytest.mark.parametrize(
    ("kind", "text"),
    [
        (ARTIST, "77"),
        (ARTIST, "discogs"),
        (ARTIST, "discogs:"),
        (ARTIST, "deezer:77"),
        (ARTIST, "discogs:0077"),
        (ARTIST, "discogs:Burial"),
        (ARTIST, "discogs:99999999999999999999"),
        (ARTIST, "discogs:٣"),
        (ARTIST, "discogs:master:5"),
        (ARTIST, "spotify:https://open.spotify.com/artist/x"),
        (ARTIST, "bandcamp:burial"),
        (LABEL, "spotify: "),
        (LABEL, "bandcamp:hyperdub"),
        (GROUP, "discogs:5"),
        (GROUP, "bandcamp:5"),
        (RELEASE, "discogs:master:5"),
    ],
)
def test_a_malformed_key_is_refused(kind: CatalogKind, text: str) -> None:
    with pytest.raises(InvalidSourceKeyError):
        parse_source_key(kind, text)


@pytest.mark.parametrize(
    ("kind", "key", "expected"),
    [
        (LABEL, SourceKey(S, "Warp Records"), ["Warp Records", "warp"]),
        (LABEL, SourceKey(S, "warp"), ["warp"]),
        (LABEL, SourceKey(S, "!!!"), ["!!!"]),
        (LABEL, SourceKey(B, "name:Warp Records"), ["name:Warp Records", "name:warp"]),
        (LABEL, SourceKey(B, "account:5"), ["account:5"]),
        (ARTIST, SourceKey(B, "5:The Bug"), ["5:The Bug", "5:bug"]),
        (ARTIST, SourceKey(S, "AbC"), ["AbC"]),
    ],
)
def test_a_name_may_be_typed_as_it_is_written(
    kind: CatalogKind, key: SourceKey, expected: list[str]
) -> None:
    assert [k.key for k in spellings(kind, key)] == expected


def test_pages_are_built_from_the_key() -> None:
    discogs = "https://www.discogs.com"
    assert source_url(ARTIST, SourceKey(D, "77")) == f"{discogs}/artist/77"
    assert source_url(LABEL, SourceKey(D, "9")) == f"{discogs}/label/9"
    assert source_url(GROUP, SourceKey(D, "master:5")) == f"{discogs}/master/5"
    assert source_url(GROUP, SourceKey(D, "release:3")) == f"{discogs}/release/3"
    assert source_url(RELEASE, SourceKey(D, "3")) == f"{discogs}/release/3"
    assert source_url(GROUP, SourceKey(S, "x")) == "https://open.spotify.com/album/x"
    assert source_url(LABEL, SourceKey(S, "warp")) is None
    assert source_url(RELEASE, SourceKey(B, "album:5")) is None
