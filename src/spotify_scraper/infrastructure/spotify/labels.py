"""Matching the label strings Spotify actually ships.

``album.label`` is free text, entered per release, so one label reaches us under several
spellings: "Warp", "Warp Records", "WARP RECORDS LTD.". Comparing them literally splits a
catalogue into pieces, so names are folded to a comparison key first.

The fold is deliberately conservative — it removes only decoration, never a distinguishing
word — because widening it merges labels that are genuinely different.
"""

import re
from typing import Final

# Decoration a label adds to its own name without changing which label it is.
_SUFFIXES: Final[frozenset[str]] = frozenset(
    {
        "records",
        "record",
        "recordings",
        "recording",
        "rec",
        "recs",
        "music",
        "musik",
        "musique",
        "group",
        "ltd",
        "limited",
        "inc",
        "llc",
        "gmbh",
        "bv",
        "ab",
        "co",
        "company",
    }
)

UNDOCUMENTED_LABEL_FILTER = (
    "`label:` is not in Spotify's OpenAPI schema, so this command relies on undocumented "
    "behaviour that may change without notice. Set SPOTIFY_SCRAPER_ALLOW_UNDOCUMENTED=true "
    "to use it anyway"
)

_PUNCTUATION = re.compile(r"[^\w\s]+", re.UNICODE)
_WHITESPACE = re.compile(r"\s+")


def normalize_label(value: str | None) -> str:
    """Fold a label name to the key two spellings of one label share.

    Lower-cases, drops punctuation, and strips a leading ``the`` plus any trailing
    corporate words. Returns ``""`` for anything that folds away to nothing, which never
    matches — an album with no label must not join every other album without one.
    """
    if not value:
        return ""
    words = _WHITESPACE.sub(" ", _PUNCTUATION.sub(" ", value.lower())).split()
    if words and words[0] == "the":
        words = words[1:]
    while len(words) > 1 and words[-1] in _SUFFIXES:
        words.pop()
    return " ".join(words)


def labels_match(stored: str | None, wanted: str, *, exact: bool = False) -> bool:
    """Say whether an album's own label is the one that was asked for."""
    if exact:
        return stored == wanted
    folded = normalize_label(stored)
    return bool(folded) and folded == normalize_label(wanted)


def label_query(label: str, years: tuple[int, int] | None = None) -> str:
    """Build the search query for a label, optionally narrowed to a span of years.

    ``label:`` is absent from Spotify's OpenAPI schema — see ``docs/spotify_api.md``. The
    quotes matter: without them a multi-word label is read as separate terms.
    """
    escaped = label.replace('"', "")
    query = f'label:"{escaped}"'
    if years is None:
        return query
    start, end = years
    span = str(start) if start == end else f"{start}-{end}"
    return f"{query} year:{span}"
