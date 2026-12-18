"""Discogs entities as stored. Ids are Discogs' own integers.

An artist, label or master is often seen only as a reference inside a release before it is
fetched; ``is_stub`` marks such rows (``fetched_at`` is then ``None``). Reference ids of ``0``
or missing ones are ``None``: the credit keeps its name without pointing at an entity.
"""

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
class DiscogsRawPayload:
    entity_type: DiscogsEntityType
    entity_id: int
    endpoint: str
    payload: dict[str, Any]
    fetched_at: datetime | None = None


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
