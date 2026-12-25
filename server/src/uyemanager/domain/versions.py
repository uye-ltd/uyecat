"""What a release title says beyond its name: version, re-edition, EP. Pure.

Adapted from deadwax (``core/versions.py``), with one difference that matters for grouping:
here a marker either names the *same work issued again* (remaster, deluxe, clean) or *another
work* (live, remix, instrumental). Only the latter becomes part of the comparison.
"""

import re
from dataclasses import dataclass, replace
from enum import StrEnum
from functools import lru_cache

from uyecat.domain.normalization import (
    DASHES,
    normalize_name,
    normalize_text,
    strip_featuring,
)


class VersionKind(StrEnum):
    original = "original"
    reissue = "reissue"
    ep = "ep"
    remix = "remix"
    live = "live"
    demo = "demo"
    cover = "cover"
    instrumental = "instrumental"
    acoustic = "acoustic"
    extended = "extended"
    edit = "edit"
    alternate = "alternate"


# Kinds that leave the work what it was.
_SAME_WORK = frozenset({VersionKind.original, VersionKind.reissue, VersionKind.ep})
# Kinds whose wording tells two versions apart ("Live at Leeds", "Todd Terry Remix").
_DETAILED = frozenset({VersionKind.remix, VersionKind.live})


def _rules(*pairs: tuple[VersionKind, str]) -> tuple[tuple[VersionKind, re.Pattern[str]], ...]:
    return tuple((kind, re.compile(pattern, re.IGNORECASE)) for kind, pattern in pairs)


# Whole-marker forms first, because "Original Mix" also contains a keyword.
_EXACT = _rules(
    (
        VersionKind.original,
        r"(?:original|album|explicit|clean|censored|edited|single)(?: mix| version)?",
    ),
    (VersionKind.ep, r"e\.?p\.?"),
    (VersionKind.extended, r"(?:extended|club|12(?:\"|''| ?inch))(?: mix| version| edit)?"),
    (
        VersionKind.edit,
        r"(?:(?:radio|single|short|7(?:\"|''| ?inch))(?: edit| mix| version)?|edit)",
    ),
)
# In order of distinctiveness: the first keyword found decides.
_KEYWORDS = _rules(
    (
        VersionKind.remix,
        r"\b(?:remix(?:es|ed)?|rmx|re-?mix|rework(?:s|ed)?|re-?edit|dub|vip|bootleg|flip|refix"
        r"|mix(?:ed)?)\b|\bedit$",
    ),
    (VersionKind.live, r"\b(?:live|en vivo|ao vivo|en directo)\b"),
    (VersionKind.demo, r"\bdemos?\b"),
    (VersionKind.cover, r"\bcovers?\b"),
    (VersionKind.instrumental, r"\binstrumentals?\b"),
    (VersionKind.acoustic, r"\b(?:acoustic|unplugged)\b"),
    (
        VersionKind.alternate,
        r"\b(?:alternate|alternative|alt\.|take \d+|mono|outtakes?|rehearsals?|karaoke)\b",
    ),
    (
        VersionKind.reissue,
        r"\b(?:remaster(?:ed)?|deluxe|expanded|anniversary|reissue|edition|bonus)\b",
    ),
)

_BRACKETED = re.compile(r"\s*[\(\[]([^()\[\]]+)[\)\]]")
_DASH_SUFFIX = re.compile(rf"\s+[{DASHES}]\s+([^{DASHES}]+)$")
_TRAILING_EP = re.compile(r"\s+e\.?p\.?$", re.IGNORECASE)
_SPELLINGS = {"vol": "volume", "pt": "part"}
# Discogs writes a title and its translation as "Original = Translation".
_PARALLEL = " = "


def classify_marker(marker: str) -> VersionKind | None:
    """Return the version a title marker such as "Live at Leeds" denotes, if any."""
    marker = marker.strip()
    for kind, pattern in _EXACT:
        if pattern.fullmatch(marker):
            return kind
    return next((kind for kind, pattern in _KEYWORDS if pattern.search(marker)), None)


@dataclass(frozen=True, slots=True)
class TitleKey:
    """A release title reduced to what grouping compares.

    ``variant`` is empty for the studio work and its re-editions. ``is_reissue`` says the title
    itself announces a re-edition, so a later year is expected. ``is_ep`` records an "EP" that
    was removed from ``key``.
    """

    key: str
    variant: str = ""
    is_reissue: bool = False
    is_ep: bool = False


@lru_cache(maxsize=4096)
def parse_title(title: str) -> TitleKey:
    """Split a title into its comparison key and what its markers say."""
    base = strip_featuring(title)
    found: list[tuple[VersionKind, str]] = []

    def take(match: re.Match[str]) -> str:
        kind = classify_marker(match[1])
        if kind is None:
            return match[0]
        found.append((kind, normalize_text(match[1])))
        return ""

    base = _BRACKETED.sub(take, base)
    base = _DASH_SUFFIX.sub(take, base).strip()
    kinds = {kind for kind, _ in found}
    shortened = _TRAILING_EP.sub("", base)
    is_ep = VersionKind.ep in kinds or shortened != base
    words = normalize_name(shortened or title).split()
    variants = sorted(
        f"{kind}:{detail}" if kind in _DETAILED else str(kind)
        for kind, detail in found
        if kind not in _SAME_WORK
    )
    return TitleKey(
        key=" ".join(_SPELLINGS.get(word, word) for word in words),
        variant="|".join(variants),
        is_reissue=VersionKind.reissue in kinds,
        is_ep=is_ep,
    )


def parallel_titles(title: str) -> tuple[TitleKey, ...]:
    """Return each part of a Discogs "Original = Translation" title as a title of its own.

    A part keeps the version of the whole title, so a marker written beside one part holds for
    all of them. Empty for a title of one part.
    """
    parts = title.split(_PARALLEL)
    if len(parts) == 1:
        return ()
    variant = parse_title(title).variant
    return tuple(
        replace(parse_title(part), variant=variant) for part in parts if normalize_text(part)
    )
