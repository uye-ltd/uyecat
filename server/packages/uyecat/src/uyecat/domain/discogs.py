"""Discogs entities as stored. Ids are Discogs' own integers.

An artist, label or master is often seen only as a reference inside a release before it is
fetched; ``is_stub`` marks such rows (``fetched_at`` is then ``None``). Reference ids of ``0``
or missing ones are ``None``: the credit keeps its name without pointing at an entity.
"""

import re
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any


class DiscogsTarget(StrEnum):
    """What a listing walk is attached to."""

    artist = "artist"
    label = "label"


class DiscogsEntityType(StrEnum):
    artist = "artist"
    label = "label"
    master = "master"
    release = "release"


@dataclass(frozen=True, slots=True)
class DiscogsArtist:
    id: int
    name: str
    real_name: str = ""
    profile: str = ""
    data_quality: str = ""
    is_stub: bool = False
    fetched_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class DiscogsLabel:
    id: int
    name: str
    profile: str = ""
    contact_info: str = ""
    data_quality: str = ""
    parent_label_id: int | None = None
    parent_label_name: str = ""
    is_stub: bool = False
    fetched_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class DiscogsMaster:
    id: int
    title: str = ""
    year: int | None = None
    main_release_id: int | None = None
    data_quality: str = ""
    is_stub: bool = False
    fetched_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class ReleaseArtist:
    """One credit line. ``is_extra`` separates ``extraartists`` from ``artists``."""

    name: str
    artist_id: int | None = None
    anv: str = ""
    join: str = ""
    role: str = ""
    tracks: str = ""
    is_extra: bool = False


@dataclass(frozen=True, slots=True)
class ReleaseLabel:
    name: str
    label_id: int | None = None
    catno: str = ""


@dataclass(frozen=True, slots=True)
class ReleaseFormat:
    name: str
    qty: int | None = None
    text: str = ""
    descriptions: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ReleaseIdentifier:
    type: str
    value: str = ""
    description: str = ""


@dataclass(frozen=True, slots=True)
class ReleaseTrack:
    """``position`` is the text printed on the release (``A1``, ``2-03``), often empty."""

    title: str
    position: str = ""
    type: str = "track"
    duration: str = ""


@dataclass(frozen=True, slots=True)
class DiscogsRelease:
    """A release with its children. Children keep their list order as position/sequence."""

    id: int
    title: str = ""
    master_id: int | None = None
    country: str = ""
    released: str = ""
    year: int | None = None
    status: str = ""
    data_quality: str = ""
    artists: tuple[ReleaseArtist, ...] = ()
    labels: tuple[ReleaseLabel, ...] = ()
    formats: tuple[ReleaseFormat, ...] = ()
    identifiers: tuple[ReleaseIdentifier, ...] = ()
    tracks: tuple[ReleaseTrack, ...] = ()
    is_stub: bool = False
    fetched_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class ListedRelease:
    """A release as it appears in an artist or label listing: id plus what the list shows."""

    id: int
    title: str = ""
    year: int | None = None
    master_id: int | None = None
    role: str = ""


@dataclass(frozen=True, slots=True)
class ListedMaster:
    """A master as an artist listing shows it. Its id is in the *master* id space.

    A master is not an edition: the editions are listed by ``/masters/{id}/versions`` and a
    master id must never be stored as a release id.
    """

    id: int
    title: str = ""
    year: int | None = None
    main_release_id: int | None = None
    role: str = ""


@dataclass(frozen=True, slots=True)
class PendingMaster:
    """A listed master whose versions are not all recorded: where to resume them."""

    id: int
    next_page: int = 1
    role: str = ""


@dataclass(frozen=True, slots=True)
class ListingPage:
    """One page of an artist, label or master-versions listing, split by kind of item."""

    page: int
    total_pages: int
    releases: tuple[ListedRelease, ...] = ()
    masters: tuple[ListedMaster, ...] = ()


@dataclass(frozen=True, slots=True)
class DiscogsRawPayload:
    entity_type: DiscogsEntityType
    entity_id: int
    endpoint: str
    payload: dict[str, Any]
    fetched_at: datetime | None = None
    # Set on reads only.
    row_id: int | None = None


@dataclass(frozen=True, slots=True)
class DiscogsFetched[T]:
    """A domain object paired with the verbatim response it was parsed from."""

    value: T
    raw: DiscogsRawPayload


@dataclass(frozen=True, slots=True)
class DiscogsSearchHit:
    """One live search result. Never stored: search is not a collection run."""

    id: int
    kind: DiscogsTarget
    title: str
    year: str = ""
    country: str = ""
    # A small picture, or nothing.
    thumb: str = ""


@dataclass(frozen=True, slots=True)
class SyncState:
    """Listing progress for one target. ``next_page`` is the first page not yet recorded."""

    target_type: DiscogsTarget
    target_id: int
    next_page: int = 1
    total_pages: int | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    updated_at: datetime | None = None


_PAGE = re.compile(
    r"(?:https?://)?(?:www\.)?discogs\.com/(?:[a-z]{2}(?:_[A-Z]{2})?/)?(artist|label)/(\d+)",
    re.IGNORECASE,
)


def parse_discogs_url(text: str) -> tuple[DiscogsTarget, int] | None:
    """Read the link of an artist or label page; ``None`` for any other text."""
    if match := _PAGE.match(text.strip()):
        return DiscogsTarget(match[1].lower()), int(match[2])
    return None
