import pytest

from uyemanager.domain.catalog import (
    CatalogSource,
    ReleaseType,
    SourceKey,
)
from uyemanager.domain.matching import (
    Verdict,
    Work,
    YearFit,
    is_distinctive,
    titles_agree_loosely,
    type_from_discogs,
    type_from_spotify,
    type_from_tracks,
    types_agree,
    year_of,
    years_agree,
)
from uyemanager.domain.versions import (
    parse_title,
)

T = ReleaseType


def work(title: str = "Untrue", *years: int, artist: str = "burial") -> Work:
    return Work(
        key=SourceKey(CatalogSource.spotify, title),
        title=parse_title(title),
        type=T.album,
        names=frozenset({artist}),
        first_year=min(years, default=None),
        years=frozenset(years),
    )


@pytest.mark.parametrize(
    ("a", "b", "fit"),
    [
        (work("X", 2007), work("X", 2007), YearFit.first),
        (work("X", 2007), work("X", 2008), YearFit.first),
        (work("X", 2007), work("X", 2009), YearFit.none),
        (work("X", 1969, 2009), work("X", 2009), YearFit.edition),
        (work("X", 1969, 2009), work("X", 2010), YearFit.edition),
        (work("X", 1969), work("X (Remastered)", 2009), YearFit.reissue),
        (work("X (Remastered)", 1969), work("X", 2009), YearFit.none),
        (work("X"), work("X", 2007), YearFit.unknown),
        (work("X"), work("X"), YearFit.unknown),
        # A self-titled reissue may be of any of the artist's self-titled albums.
        (
            work("Weezer", 1994, artist="weezer"),
            work("Weezer (Deluxe)", 2004, artist="weezer"),
            YearFit.none,
        ),
    ],
)
def test_years(a: Work, b: Work, fit: YearFit) -> None:
    assert years_agree(a, b) is fit
    assert years_agree(b, a) is fit


@pytest.mark.parametrize(
    ("a", "b", "verdict"),
    [
        (T.album, T.album, Verdict.yes),
        (T.short, T.single, Verdict.yes),
        (T.short, T.ep, Verdict.yes),
        (T.single, T.ep, Verdict.maybe),
        (T.ep, T.album, Verdict.maybe),
        (T.compilation, T.album, Verdict.maybe),
        (T.album, T.single, Verdict.no),
        (T.album, T.short, Verdict.no),
        (T.compilation, T.single, Verdict.no),
        (T.unknown, T.album, Verdict.maybe),
        (T.unknown, T.unknown, Verdict.maybe),
    ],
)
def test_types(a: T, b: T, verdict: Verdict) -> None:
    assert types_agree(a, b) is verdict
    assert types_agree(b, a) is verdict


@pytest.mark.parametrize(
    "title",
    [
        "Greatest Hits",
        "The Best Of",
        "Live",
        "Untitled",
        "1999",
        "Volume 2",
        "EP",
        "Burial",
        "Ok",
        "",
        "Remixes",
        "The Collection",
    ],
)
def test_common_titles_prove_nothing(title: str) -> None:
    assert not is_distinctive(work(title))


@pytest.mark.parametrize(
    "title", ["Untrue", "Группа крови", "夜", "Live Forever", "Hits From Mars"]
)
def test_distinctive_titles(title: str) -> None:
    assert is_distinctive(work(title))


@pytest.mark.parametrize(
    ("a", "b", "agree"),
    [
        ("OK Computer", "OK Computer", True),
        ("OK Computer", "OK Computer OKNOTOK 1997 2017", True),
        ("Selected Ambient Works 85-92", "Selected Ambient Works 85 - 92", True),
        ("Colours", "Colors", True),
        ("Anthology 1", "Anthology 2", False),
        ("Night Songs", "Night Songs Vol. 2", False),
        ("Night Songs", "Night Songs 2", False),
        ("Nevermind", "Nevermind (Live)", False),
        ("Nevermind", "In Utero", False),
        ("Live", "Live at Leeds", False),
        ("", "", False),
    ],
)
def test_titles_behind_one_barcode(a: str, b: str, agree: bool) -> None:
    assert titles_agree_loosely(parse_title(a), parse_title(b)) is agree
    assert titles_agree_loosely(parse_title(b), parse_title(a)) is agree


def test_types_from_sources() -> None:
    plain, ep = parse_title("X"), parse_title("X EP")
    assert type_from_spotify("single", plain) is T.short
    assert type_from_spotify("single", ep) is T.ep
    assert type_from_spotify("compilation", plain) is T.compilation
    assert type_from_spotify(None, plain) is T.unknown
    assert type_from_discogs(["LP", "Album", "Compilation"], 12, plain) is T.compilation
    assert type_from_discogs(["LP", "Reissue"], 12, plain) is T.album
    assert type_from_discogs(['12"', "EP"], 4, plain) is T.ep
    assert type_from_discogs(['12"', "Maxi-Single"], 4, plain) is T.single
    assert type_from_discogs(['12"'], 2, plain) is T.short
    assert type_from_discogs([], 0, plain) is T.unknown
    assert type_from_tracks(10, plain) is T.album


@pytest.mark.parametrize(
    ("text", "year"),
    [("1999", 1999), ("1999-05-17", 1999), ("0000", None), ("", None), (None, None), ("?", None)],
)
def test_year_of(text: str | None, year: int | None) -> None:
    assert year_of(text) == year
