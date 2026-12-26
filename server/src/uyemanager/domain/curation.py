"""The user's own data about entries of the catalog: tags, notes, favourites and hiding. Pure.

Catalog ids change and ``db reset`` starts them again, so what is stored names source keys, as a
match decision does. It is written for every record an entry is made of, and an entry has what
any of its records has. So when two entries become one they have the data of both (tags joined,
both notes kept), and when one splits each part keeps what it had while they were one.
"""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from uyecat.domain.errors import (
    ScraperError,
)

MAX_TAG_LENGTH = 50
MAX_NOTE_LENGTH = 10_000


class CurationKind(StrEnum):
    """What can carry data of the user. ``group`` is a release as a work."""

    artist = "artist"
    label = "label"
    group = "group"
    track = "track"


class InvalidTagError(ScraperError):
    """The text cannot be a tag."""


@dataclass(frozen=True, slots=True)
class Marks:
    """What a list shows of the user's data about an entry."""

    favourite: bool = False
    hidden: bool = False
    tags: tuple[str, ...] = ()
    noted: bool = False


@dataclass(frozen=True, slots=True)
class OwnData:
    favourite: bool = False
    hidden: bool = False
    tags: tuple[str, ...] = ()
    # The notes of its records, each once: two after a merge of two noted entries.
    note: str = ""
    noted_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class OwnChange:
    """What to set; ``None`` leaves as it is. An empty note removes it."""

    favourite: bool | None = None
    hidden: bool | None = None
    note: str | None = None


@dataclass(frozen=True, slots=True)
class OwnFilter:
    """Which entries of a list, by the user's data. Hidden ones are in no list unless asked for."""

    tag: str | None = None
    favourite: bool | None = None
    hidden: bool = False


@dataclass(frozen=True, slots=True)
class KindCounts:
    artists: int = 0
    labels: int = 0
    releases: int = 0
    tracks: int = 0


@dataclass(frozen=True, slots=True)
class TagCount:
    tag: str
    counts: KindCounts


@dataclass(frozen=True, slots=True)
class OwnSummary:
    """How many entries of the catalog the user's data is about."""

    tags: tuple[TagCount, ...]
    favourites: KindCounts
    hidden: KindCounts


def tag_text(text: str) -> str:
    """Return a tag as it is stored: without spaces around or doubled.

    Raises:
        InvalidTagError: nothing is left, it is too long or has control characters.
    """
    tag = " ".join(text.split())
    if not tag:
        raise InvalidTagError("a tag cannot be empty")
    if len(tag) > MAX_TAG_LENGTH:
        raise InvalidTagError(f"a tag has at most {MAX_TAG_LENGTH} characters")
    if not tag.isprintable():
        raise InvalidTagError("a tag cannot have control characters")
    return tag


def tag_key(tag: str) -> str:
    """Return what tags are compared by."""
    return " ".join(tag.split()).casefold()
