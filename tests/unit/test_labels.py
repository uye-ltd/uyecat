"""Folding the several spellings one label ships under."""

import pytest

from spotify_scraper.domain.labels import labels_match, normalize_label
from spotify_scraper.infra.spotify.labels import (
    label_query,
)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("Warp Records", "warp"),
        ("WARP RECORDS LTD.", "warp"),
        ("warp", "warp"),
        ("The Leaf Label", "leaf label"),
        ("RVNG Intl.", "rvng intl"),
        ("Dark Entries Records", "dark entries"),
        ("Ghostly International", "ghostly international"),
        ("Not  Not   Fun", "not not fun"),
        ("Editions Mego GmbH", "editions mego"),
    ],
)
def test_decoration_is_folded_away(value: str, expected: str) -> None:
    assert normalize_label(value) == expected


@pytest.mark.parametrize("value", ["", None, "   ", "..."])
def test_nothing_folds_to_nothing(value: str | None) -> None:
    assert normalize_label(value) == ""


def test_a_label_named_only_by_a_suffix_keeps_it() -> None:
    """`Records` is a real label name; stripping it to nothing would merge it with silence."""
    assert normalize_label("Records") == "records"
    assert normalize_label("Music Group") == "music"


# --- matching ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("stored", "wanted"),
    [
        ("Warp Records", "Warp"),
        ("Warp", "WARP RECORDS LTD."),
        ("4AD", "4ad"),
        ("RVNG Intl.", "RVNG Intl"),
    ],
)
def test_spellings_of_one_label_match(stored: str, wanted: str) -> None:
    assert labels_match(stored, wanted)


@pytest.mark.parametrize(
    ("stored", "wanted"),
    [
        ("Warped Records", "Warp"),
        ("Muted Vision", "Mute"),
        ("Stroom", "Stroom Ost"),
    ],
)
def test_different_labels_do_not_match(stored: str, wanted: str) -> None:
    assert not labels_match(stored, wanted)


def test_an_album_with_no_label_matches_nothing() -> None:
    """Otherwise every unlabelled album would join whichever label was asked for."""
    assert not labels_match(None, "Warp")
    assert not labels_match("", "Warp")
    assert not labels_match(None, "")


def test_exact_demands_the_same_string() -> None:
    assert labels_match("Warp Records", "Warp Records", exact=True)
    assert not labels_match("Warp Records", "Warp", exact=True)
    assert not labels_match("warp records", "Warp Records", exact=True)


# --- query building ---------------------------------------------------------


def test_a_multi_word_label_is_quoted() -> None:
    """Unquoted, Spotify reads it as separate terms and the filter stops meaning anything."""
    assert label_query("Warp Records") == 'label:"Warp Records"'


def test_quotes_in_a_name_cannot_break_out_of_the_filter() -> None:
    assert label_query('Ro"om 40') == 'label:"Room 40"'


def test_a_span_of_years_narrows_the_query() -> None:
    assert label_query("Warp", (1990, 1999)) == 'label:"Warp" year:1990-1999'


def test_a_single_year_is_not_written_as_a_span() -> None:
    assert label_query("Warp", (1994, 1994)) == 'label:"Warp" year:1994'
