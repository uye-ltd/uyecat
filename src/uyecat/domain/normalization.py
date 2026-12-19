"""Comparison keys for names and titles from different sources. Pure.

Adapted from deadwax (``core/normalize.py``). A key is for comparison only and is never shown
or stored as a name. An empty key means "nothing to compare" and must not match anything,
itself included; callers check for it.
"""

import re
import unicodedata
from typing import Final

DASHES: Final = "-\u2010\u2011\u2012\u2013\u2014\u2015\u2212"
_QUOTES: Final = "\"'\u201c\u201d\u2018\u2019\u00ab\u00bb\u201e"
_PUNCTUATION_FOLD = str.maketrans({**dict.fromkeys(DASHES, "-"), **dict.fromkeys(_QUOTES, "'")})

# Latin letters that Unicode does not decompose into a base letter and a mark.
_LATIN_LETTERS = str.maketrans(
    {"ø": "o", "đ": "d", "ł": "l", "ħ": "h", "\u0131": "i", "æ": "ae", "œ": "oe", "þ": "th"}
)

_FEATURING = r"(?:feat\.?|ft\.?|featuring)"
_FEATURING_BRACKETED = re.compile(rf"\s*[\(\[]{_FEATURING}\s+[^()\[\]]+[\)\]]", re.IGNORECASE)
_FEATURING_TRAILING = re.compile(rf"\s+{_FEATURING}\s+.+$", re.IGNORECASE)

# Discogs tells namesakes apart with a number: "Name (2)". Numbering starts at 2.
_DISAMBIGUATION = re.compile(r"\s+\((?:[2-9]|[1-9]\d+)\)\s*$")

_VARIOUS = re.compile(
    r"v\.?\s*[/.]?\s*a\.?|various(?:\s+artists?)?|varios(?:\s+artistas)?"
    r"|verschiedene(?:\s+(?:interpreten|künstler|kunstler))?|разные\s+исполнители"
)
_PLACEHOLDERS: Final = frozenset({"unknown artist", "no artist", "anonymous", "unknown", "n a"})

_SEPARATOR = r"[\s_\-\u00ad]"
_SELF_RELEASED = re.compile(
    rf"not{_SEPARATOR}+on{_SEPARATOR}+label\b.*"
    rf"|self{_SEPARATOR}*(?:released?|published)"
    rf"|\W*no{_SEPARATOR}+label\W*|\W*none\W*"
)


def _strip_latin_marks(text: str) -> str:
    """Drop diacritics from Latin letters only, so Cyrillic й or Japanese ガ stay intact."""
    kept: list[str] = []
    previous_is_latin = False
    for char in unicodedata.normalize("NFD", text):
        if unicodedata.combining(char):
            if not previous_is_latin:
                kept.append(char)
            continue
        previous_is_latin = "LATIN" in unicodedata.name(char, "")
        kept.append(char)
    return unicodedata.normalize("NFC", "".join(kept))


def fold(text: str) -> str:
    """Fold compatibility forms, case, dash and quote variants, and Latin diacritics."""
    if text.isascii():
        return text.casefold().replace('"', "'")
    folded = unicodedata.normalize("NFKC", text).translate(_PUNCTUATION_FOLD).casefold()
    return _strip_latin_marks(folded).translate(_LATIN_LETTERS)


def _is_word_char(char: str) -> bool:
    # Vowel signs of Indic and Thai scripts are marks, not letters. Dropping them would give
    # different words one key.
    return char.isalnum() or unicodedata.category(char).startswith("M")


def normalize_text(text: str) -> str:
    """Build a key of folded words of any script, separated by single spaces."""
    folded = fold(text).replace("&", " and ")
    return " ".join("".join(c if _is_word_char(c) else " " for c in folded).split())


def normalize_name(text: str) -> str:
    """Like ``normalize_text``, but a name made only of symbols ("!!!") keeps its folded text."""
    return normalize_text(text) or " ".join(fold(text).split())


def strip_featuring(text: str) -> str:
    """Remove "feat." credits from a title or an artist credit."""
    return _FEATURING_TRAILING.sub("", _FEATURING_BRACKETED.sub("", text)).strip()


def strip_disambiguation(name: str) -> str:
    """Remove the Discogs suffix of "Name (2)". Apply to Discogs names only."""
    return _DISAMBIGUATION.sub("", name) or name


def normalize_artist(name: str) -> str:
    """Build the key of one artist's name, without a leading "The".

    A "feat." credit is part of the name here: an entity called "A feat. B" is not A. Callers
    with a free text credit strip it first.
    """
    key = normalize_name(name)
    return key.removeprefix("the ") if key != "the" else key


def is_various(name: str) -> bool:
    """Whether a name is the credit of a compilation: "VA", "V/A", "Various (Artists)"."""
    return _VARIOUS.fullmatch(fold(name).strip()) is not None


def is_placeholder_artist(name: str) -> bool:
    """Whether a name stands for "nobody in particular", so it identifies no artist."""
    stripped = strip_disambiguation(name)
    key = normalize_name(stripped)
    return not key or is_various(stripped) or key in _PLACEHOLDERS


def is_self_released(label: str) -> bool:
    """Whether a label value says there is no label: "Not On Label (X Self-released)"."""
    return _SELF_RELEASED.fullmatch(fold(label).strip()) is not None
