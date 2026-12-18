import pytest

from spotify_scraper.domain.normalization import (
    is_placeholder_artist,
    is_self_released,
    normalize_artist,
    normalize_name,
    normalize_text,
    strip_disambiguation,
    strip_featuring,
)


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("Björk", "BJORK"),
        ("Simon & Garfunkel", "Simon and Garfunkel"),
        ("The Beatles", "Beatles"),
        ("Röyksopp", "Ro\u0308yksopp"),
        ("Mø", "Mo"),
        ("КИНО", "Кино"),
        ("Guns N\u2019 Roses", "Guns N' Roses"),
        ("\uff21\uff22\uff22\uff21", "abba"),
    ],
)
def test_spellings_of_one_artist_share_a_key(left: str, right: str) -> None:
    assert normalize_artist(left) == normalize_artist(right) != ""


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("Край", "Краи"),  # й is a letter, not и with a mark
        ("ガ", "カ"),
        ("की", "का"),  # only the vowel sign differs
        ("A feat. B", "A"),
        ("Aurora", "Aurora (2)"),  # the number is dropped explicitly, by strip_disambiguation
    ],
)
def test_different_names_keep_different_keys(left: str, right: str) -> None:
    assert normalize_artist(left) != normalize_artist(right)


def test_a_name_of_symbols_still_compares() -> None:
    assert normalize_text("!!!") == ""
    assert normalize_name("!!!") == "!!!"
    assert normalize_artist("The The") == "the"
    assert normalize_artist("the") == "the"
    assert normalize_artist("  ") == ""


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Aurora (2)", "Aurora"),
        ("Aurora (17)", "Aurora"),
        ("Aurora", "Aurora"),
        ("Aurora (1)", "Aurora (1)"),
        ("Aurora (UK)", "Aurora (UK)"),
        ("(2)", "(2)"),
    ],
)
def test_strip_disambiguation(name: str, expected: str) -> None:
    assert strip_disambiguation(name) == expected


@pytest.mark.parametrize("name", ["VA", "V/A", "V.A.", "Various", "Various Artists", "various"])
def test_various_is_nobody(name: str) -> None:
    assert is_placeholder_artist(name)


@pytest.mark.parametrize("name", ["", " ", "Unknown Artist", "No Artist", "Unknown Artist (2)"])
def test_other_placeholders(name: str) -> None:
    assert is_placeholder_artist(name)


@pytest.mark.parametrize("name", ["Vader", "Various Production", "Val", "!!!", "Вася"])
def test_real_artists_are_not_placeholders(name: str) -> None:
    assert not is_placeholder_artist(name)


@pytest.mark.parametrize(
    "label",
    [
        "Not On Label",
        "Not On Label (Aurora Self-released)",
        "not on label",
        "Self-Released",
        "self released",
        "Selfreleased",
        "[no label]",
        "None",
    ],
)
def test_self_released(label: str) -> None:
    assert is_self_released(label)


@pytest.mark.parametrize("label", ["Warp", "", "Self Made Music", "Not Now Music", "Nonesuch"])
def test_labels_are_not_self_released(label: str) -> None:
    assert not is_self_released(label)


def test_strip_featuring() -> None:
    assert strip_featuring("Song (feat. Guest) [Live]") == "Song [Live]"
    assert strip_featuring("A ft. B") == "A"
    assert strip_featuring("Left") == "Left"
