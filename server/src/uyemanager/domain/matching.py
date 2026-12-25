"""Pairwise rules: may two source records describe the same thing? Pure.

A rule answers ``Verdict.yes``, ``maybe`` or ``no``. Only ``yes`` can join anything, ``maybe``
becomes a pending suggestion. A wrong merge is worse than a missed one, so missing data (no
year, unknown type) is ``maybe``, never ``yes``.

How the answers are combined, and in which order, is ``domain/resolution.py``.
"""

import re
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from difflib import SequenceMatcher
from enum import IntEnum
from typing import Final

from uyemanager.domain.catalog import (
    ReleaseType,
    SourceArtist,
    SourceKey,
)
from uyemanager.domain.versions import (
    TitleKey,
)

# Release dates of one work differ between sources by a year around New Year and by region.
YEAR_TOLERANCE: Final = 1
# How many distinctive titles two artists of one name must share, when no barcode helps.
MIN_SHARED_TITLES: Final = 2
# A title shorter than this is too common to identify an artist (Latin script and the like).
MIN_DISTINCTIVE_LENGTH: Final = 5
# How alike two titles must be once a shared barcode already speaks for them.
BARCODE_TITLE_RATIO: Final = 0.85

_SINGLE_MAX_TRACKS: Final = 6
_YEAR = re.compile(r"[1-9]\d{3}")

# Titles made only of these words, or of numbers, are shared by unrelated artists.
_COMMON: Final = (
    "the a an of and in at on very best greatest hits hit live remix remixes remixed ep lp album "
    "single singles collection collected demo demos untitled volume part anthology essential "
    "essentials early years sampler compilation b side sides rarities selected works session "
    "sessions split mixtape intro one two three four five i ii iii iv v vi vii viii ix x unplugged "
    "christmas acoustic instrumental instrumentals tracks songs tapes tape archive archives "
    "complete recordings studio mix edits dubs versions new first second debut vol no"
)
_COMMON_WORDS: Final = frozenset(_COMMON.split())
# After a title these start another item of a series, not a subtitle.
_SERIAL_WORDS: Final = frozenset(
    {"volume", "part", "no", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x", "two", "three"}
)
# Titles an artist reuses for different works, sometimes within one year.
_REUSED_TITLES: Final = frozenset(
    {"", "untitled", "split", "ep", "single", "demo", "demos", "remix", "remixes", "sampler"}
)


class Verdict(IntEnum):
    no = 0
    maybe = 1
    yes = 2


class YearFit(IntEnum):
    """How two works agree on time, weakest first."""

    none = 0
    unknown = 1
    # Only because the later title says it is a re-edition.
    reissue = 2
    # A year of some edition, though not the first one.
    edition = 3
    first = 4


@dataclass(frozen=True, slots=True)
class Work:
    """One source's idea of a release group, reduced to what is compared.

    ``years`` are the years of all its editions and ``first_year`` the earliest. ``names`` are
    the comparison names of its main artists. ``parallel`` holds the parts of a Discogs
    "Original = Translation" title, which only ever raise a question.
    """

    key: SourceKey
    title: TitleKey
    type: ReleaseType
    artists: tuple[SourceKey, ...] = ()
    names: frozenset[str] = frozenset()
    first_year: int | None = None
    years: frozenset[int] = frozenset()
    parallel: tuple[TitleKey, ...] = ()


def year_of(text: str | None) -> int | None:
    """Return the year a date such as "1994-03" starts with."""
    match = _YEAR.match(text or "")
    return int(match[0]) if match else None


def names_compatible(a: SourceArtist, b: SourceArtist) -> bool:
    return not a.names.isdisjoint(b.names)


def is_self_titled(work: Work) -> bool:
    return work.title.key in work.names


def is_distinctive(work: Work) -> bool:
    """Whether sharing this title says anything about who the artist is."""
    return is_distinctive_title(work.title, work.names)


def is_distinctive_title(title: TitleKey, names: Collection[str]) -> bool:
    """Whether a title is neither one of the artist's *names* nor made of common words."""
    words = title.key.split()
    if title.key in names or all(word in _COMMON_WORDS or word.isdigit() for word in words):
        return False
    letters = "".join(words)
    return len(letters) >= MIN_DISTINCTIVE_LENGTH or not letters.isascii()


def identifies_work(title: TitleKey) -> bool:
    """Whether one artist is unlikely to have used this title for two works in a year."""
    return title.key not in _REUSED_TITLES


def types_agree(a: ReleaseType, b: ReleaseType) -> Verdict:
    """Compare release types. Known, different types are never the same work automatically."""
    if ReleaseType.unknown in (a, b):
        return Verdict.maybe
    if a is b:
        return Verdict.yes
    pair = {a, b}
    if ReleaseType.short in pair and pair & {ReleaseType.single, ReleaseType.ep}:
        return Verdict.yes
    close = (
        {ReleaseType.single, ReleaseType.ep},
        {ReleaseType.ep, ReleaseType.album},
        {ReleaseType.compilation, ReleaseType.album},
    )
    return Verdict.maybe if pair in close else Verdict.no


def years_agree(a: Work, b: Work) -> YearFit:
    """Compare release years within ``YEAR_TOLERANCE``, the first year of each counting most.

    A title that announces a re-edition ("2011 Remaster") may be later than the original by any
    amount, except when the title is the artist's name: such artists tend to have several.
    """
    if a.first_year is None or b.first_year is None:
        return YearFit.unknown
    if abs(a.first_year - b.first_year) <= YEAR_TOLERANCE:
        return YearFit.first
    if any(
        year + shift in b.years
        for year in a.years
        for shift in range(-YEAR_TOLERANCE, YEAR_TOLERANCE + 1)
    ):
        return YearFit.edition
    earlier, later = (a, b) if a.first_year < b.first_year else (b, a)
    if later.title.is_reissue and not is_self_titled(earlier) and not is_self_titled(later):
        return YearFit.reissue
    return YearFit.none


def titles_agree_loosely(a: TitleKey, b: TitleKey) -> bool:
    """Compare titles of releases that already share a barcode.

    The versions must be the same and so must every number, so "Volume 1" is not "Volume 2".
    Otherwise one title may extend the other, or they may differ slightly in spelling.
    """
    if a.variant != b.variant or not a.key or not b.key:
        return False
    if a.key == b.key:
        return True
    left, right = a.key.split(), b.key.split()
    shorter, longer = sorted((left, right), key=len)
    if longer[: len(shorter)] == shorter and not all(w in _COMMON_WORDS for w in shorter):
        following = longer[len(shorter)]
        return not following.isdigit() and following not in _SERIAL_WORDS
    if [w for w in left if w.isdigit()] != [w for w in right if w.isdigit()]:
        return False
    return SequenceMatcher(None, a.key, b.key).ratio() >= BARCODE_TITLE_RATIO


def type_from_tracks(count: int, title: TitleKey) -> ReleaseType:
    """Guess a type when a source does not state one. No tracks known means ``unknown``."""
    if title.is_ep:
        return ReleaseType.ep
    if count <= 0:
        return ReleaseType.unknown
    return ReleaseType.short if count <= _SINGLE_MAX_TRACKS else ReleaseType.album


def type_from_spotify(album_type: str | None, title: TitleKey) -> ReleaseType:
    if album_type == "single":
        return ReleaseType.ep if title.is_ep else ReleaseType.short
    if album_type in {"album", "compilation"}:
        return ReleaseType(album_type)
    return ReleaseType.unknown


def type_from_discogs(
    descriptions: Iterable[str], track_count: int, title: TitleKey
) -> ReleaseType:
    """Read the type from format descriptions, or guess it when they do not say."""
    words = {description.casefold() for description in descriptions}
    for names, release_type in (
        ({"compilation", "sampler"}, ReleaseType.compilation),
        ({"album", "lp"}, ReleaseType.album),
        ({"ep", "mini-album"}, ReleaseType.ep),
        ({"single", "maxi-single"}, ReleaseType.single),
    ):
        if words & names:
            return release_type
    return type_from_tracks(track_count, title)
