"""Bandcamp entities as stored, and the values that cross the fetcher/parser ports.

Ids are Bandcamp's own numbers, and **albums and tracks are separate id spaces**: album 5 and
track 5 are different things, so a release is keyed by ``(item_type, id)`` and never by the
id alone. Accounts (bands and labels) have a third space of their own.

The *seller* (``account_id``) and the *artist* are different facts. A release is sold from an
account; on a label's account the artist is somebody else, so ``artist`` is free text kept
beside the seller and never derived from it.

An account or release first seen as a reference (a listing names it) is a stub: ``is_stub``
set, ``fetched_at`` ``None``. Free-text fields default to ``""`` and numbers to ``None`` when
the source did not say: every optional field must tolerate being absent.
"""

from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from urllib.parse import urlsplit

from uyecat.domain.errors import (
    InvalidBandcampUrlError,
)


class BandcampItemType(StrEnum):
    """What a release is. Each type has its own id space."""

    album = "album"
    track = "track"


class BandcampEntityType(StrEnum):
    """What a stored raw payload describes."""

    account = "account"
    album = "album"
    track = "track"


class BandcampDocumentKind(StrEnum):
    """What a locator asks the fetcher for. Says nothing about the format that comes back."""

    account = "account"
    listing = "listing"
    release = "release"


def host_of(url: str) -> str:
    """Return the lower-cased host of an absolute http(s) URL; anything else is refused."""
    refusal = f"not an absolute http(s) URL with a host: {url!r}"
    try:
        parts = urlsplit(url.strip())
    except ValueError as exc:
        raise InvalidBandcampUrlError(refusal) from exc
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise InvalidBandcampUrlError(refusal)
    return parts.hostname.lower()


@dataclass(frozen=True, slots=True)
class BandcampAccount:
    """A band or label account. ``host`` is where it is served from (``name.example.com``)."""

    id: int
    is_label: bool = False
    host: str = ""
    name: str = ""
    location: str = ""
    is_stub: bool = False
    fetched_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class BandcampTrack:
    """A track of a release. ``id`` is in the *track* id space, ``None`` when not given."""

    title: str
    id: int | None = None
    number: int | None = None
    artist: str = ""
    isrc: str = ""
    duration_seconds: int | None = None


@dataclass(frozen=True, slots=True)
class BandcampRelease:
    """A release with its children; ``tracks`` and ``tags`` keep their list order.

    For ``item_type`` track, ``tracks`` is empty or holds the track itself.
    """

    item_type: BandcampItemType
    id: int
    account_id: int
    title: str = ""
    artist: str = ""
    release_date: date | None = None
    upc: str = ""
    label: str = ""
    art_id: int | None = None
    url: str = ""
    tags: tuple[str, ...] = ()
    tracks: tuple[BandcampTrack, ...] = ()
    is_stub: bool = False
    fetched_at: datetime | None = None
    # True when the artist name matched only a title/credit on a release owned by someone
    # else (a feature or remix), rather than the account's own artist credit.
    is_feature: bool = False
    # When the source was found not to have it (any more); set on reads only.
    gone_at: datetime | None = None

    @property
    def key(self) -> tuple[BandcampItemType, int]:
        return (self.item_type, self.id)


@dataclass(frozen=True, slots=True)
class ListedRelease:
    """A release as an account's listing shows it: its key plus what the list happens to show.

    ``account_id`` is the seller when the listing says so; ``None`` means the account being
    listed. ``url`` is what a release locator needs, so it is required for a release to be
    fetched later.
    """

    item_type: BandcampItemType
    id: int
    url: str = ""
    title: str = ""
    artist: str = ""
    account_id: int | None = None

    @property
    def key(self) -> tuple[BandcampItemType, int]:
        return (self.item_type, self.id)


@dataclass(frozen=True, slots=True)
class BandcampListingPage:
    """One page of an account's listing.

    ``has_more`` says whether another page follows; the use case numbers the pages itself.
    A source that returns everything at once answers one page with ``has_more=False``.
    """

    releases: tuple[ListedRelease, ...] = ()
    has_more: bool = False
    total_pages: int | None = None


@dataclass(frozen=True, slots=True)
class BandcampSearchHit:
    """One result of a Bandcamp search: an account, an album or a standalone track.

    Search results are references, not full entities: they carry enough to decide whether to
    fetch the account or release at ``url``. ``account_id``/``account_name`` are the seller
    and displayed artist for release hits, and ``album_id`` is set for tracks that belong to
    an album (so a name search can leave those to the album hit instead of storing every track
    as another release).
    """

    kind: BandcampEntityType
    id: int
    name: str = ""
    url: str = ""
    account_id: int | None = None
    account_name: str = ""
    album_id: int | None = None
    album_name: str = ""
    is_label: bool = False
    location: str = ""


@dataclass(frozen=True, slots=True)
class BandcampSearchPage:
    """One page of search hits, with whether the source has another page."""

    hits: tuple[BandcampSearchHit, ...] = ()
    has_more: bool = False
    total_pages: int | None = None


@dataclass(frozen=True, slots=True)
class BandcampLocator:
    """What to fetch, deliberately not tied to any transport.

    ``url`` may name a web page, an API resource or a file of an export: whatever the fetcher
    implementation understands.

    ``page`` counts from 1 and only matters for listings. ``account_id`` (listings) and
    ``item_type`` / ``item_id`` (releases) are given when the use case already knows them.
    """

    kind: BandcampDocumentKind
    url: str
    page: int = 1
    account_id: int | None = None
    item_type: BandcampItemType | None = None
    item_id: int | None = None


@dataclass(frozen=True, slots=True)
class BandcampDocument:
    """What a fetcher returns: one response, as text, plus where and when it came from."""

    url: str
    body: str
    content_type: str = ""
    fetched_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class BandcampRawPayload:
    """The document an entity was parsed from, kept verbatim."""

    entity_type: BandcampEntityType
    entity_id: int
    document: BandcampDocument
    row_id: int | None = None


@dataclass(frozen=True, slots=True)
class SyncState:
    """Listing progress for one account. ``next_page`` is the first page not yet recorded."""

    account_id: int
    next_page: int = 1
    total_pages: int | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    updated_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class BandcampAccountStatus:
    """Local summary of one stored account and its listing, for ``bandcamp status``."""

    account_id: int
    name: str = ""
    host: str = ""
    is_label: bool = False
    is_stub: bool = False
    listed: int = 0
    fetched: int = 0
    stubs: int = 0
    gone: int = 0
    next_page: int = 1
    total_pages: int | None = None
    listing_completed: bool = False
