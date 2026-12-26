"""What the interface reads of the collection. Read models only; nothing here is written.

Ids are those of the catalog. They survive a rebuild while the members of an entry stay
together, a merge or a split retires some, and ``db reset`` starts them again. Source keys last.

Names and titles of the catalog may come from Discogs, so everything that carries one also says
which sources are behind it and, with Discogs among them, when that data was fetched.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from uyecat.domain.errors import (
    ScraperError,
)
from uyemanager.domain.catalog import (
    CatalogKind,
    CatalogSource,
    CreditRole,
    ReleaseType,
    SourceKey,
)
from uyemanager.domain.curation import (
    Marks,
    OwnFilter,
)


class EntryNotFoundError(ScraperError):
    """The catalog has no such entry, or not any more."""


class InvalidCursorError(ScraperError):
    """The cursor was not given by this list, or is damaged."""


class EntrySort(StrEnum):
    name = "name"
    added = "added"
    releases = "releases"


class ReleaseSort(StrEnum):
    name = "name"
    added = "added"
    year = "year"


class Collected(StrEnum):
    """How many of the linked sources have been walked to the end."""

    all = "all"
    some = "some"
    none = "none"


class ArtistLibrary(StrEnum):
    followed = "followed"
    # Followed, or credited on a saved album or track.
    saved = "saved"
    # Was followed or saved at an earlier scan, and is neither now.
    former = "former"


@dataclass(frozen=True, slots=True)
class Page[T]:
    """``next_cursor`` is ``None`` on the last page."""

    items: Sequence[T]
    next_cursor: str | None = None


@dataclass(frozen=True, slots=True)
class Stamp:
    """Where the data of an entry comes from.

    ``discogs_fetched_at`` is the oldest fetch among its Discogs records, and ``None`` only
    when Discogs has no part in it.
    """

    sources: tuple[CatalogSource, ...] = ()
    discogs_fetched_at: datetime | None = None


class Stamped:
    """Carries a ``stamp``, and says what is in it as its own."""

    __slots__ = ()
    stamp: Stamp

    @property
    def sources(self) -> tuple[CatalogSource, ...]:
        return self.stamp.sources

    @property
    def discogs_fetched_at(self) -> datetime | None:
        return self.stamp.discogs_fetched_at


@dataclass(frozen=True, slots=True)
class Named(Stamped):
    """An entry by name. ``id`` is ``None`` for a credit that names nobody, such as "Various"."""

    id: int | None
    name: str
    stamp: Stamp = Stamp()


@dataclass(frozen=True, slots=True)
class EntryFilter:
    """Which artists or labels. ``library`` of a label is read as "has something saved"."""

    query: str | None = None
    source: CatalogSource | None = None
    library: ArtistLibrary | None = None
    collected: Collected | None = None
    own: OwnFilter = field(default_factory=OwnFilter)


class CollectionState(StrEnum):
    complete = "complete"
    partial = "partial"
    not_collected = "not_collected"
    # Nothing of this source is linked to the entry.
    unlinked = "unlinked"
    # Nothing records whether it was walked.
    unknown = "unknown"


@dataclass(frozen=True, slots=True)
class WalkFacts:
    """What is stored about collecting one source record of an artist or label.

    ``listed`` and ``missing`` are ``None`` where the source keeps no listing: ``missing`` counts
    listed releases not fetched yet. ``started`` says that a listing has been begun.
    """

    key: SourceKey
    completed_at: datetime | None = None
    started: bool = False
    stored: int = 0
    listed: int | None = None
    missing: int | None = None
    # What a job for this record would be asked about: an id, or the address of a page.
    subject: str | None = None
    name: str = ""
    url: str | None = None
    tracked: bool = True


@dataclass(frozen=True, slots=True)
class Completeness:
    source: CatalogSource
    state: CollectionState
    facts: WalkFacts | None = None


@dataclass(frozen=True, slots=True)
class SourceCoverage:
    """How much of an artist or label one source has given, all its records together.

    ``listed`` and ``missing`` are ``None`` unless every record of the source has a listing.
    """

    source: CatalogSource
    state: CollectionState
    stored: int = 0
    listed: int | None = None
    missing: int | None = None
    # Releases of the catalog the source has a record of, however they came.
    known: int = 0


def completeness(walks: Sequence[WalkFacts]) -> tuple[Completeness, ...]:
    """Say of every source how much of an artist or label has been collected.

    A source may have several records of one entry, each with a state of its own. A source
    with none of them is ``unlinked``: a job would have to search it by name.
    """
    found = [Completeness(walk.key.source, _state(walk), walk) for walk in walks]
    linked = {walk.key.source for walk in walks}
    found += [
        Completeness(source, CollectionState.unlinked)
        for source in CatalogSource
        if source not in linked
    ]
    order = list(CatalogSource)
    return tuple(
        sorted(found, key=lambda c: (order.index(c.source), c.facts.key if c.facts else ""))
    )


def coverage(
    walks: Sequence[WalkFacts], known: Mapping[CatalogSource, int]
) -> tuple[SourceCoverage, ...]:
    """Put the records of each source together, one line per source."""
    records = completeness(walks)
    result = []
    for source in CatalogSource:
        own = [record for record in records if record.source is source]
        facts = [record.facts for record in own if record.facts]
        listed = [f.listed for f in facts if f.listed is not None]
        whole = bool(facts) and len(listed) == len(facts)
        result.append(
            SourceCoverage(
                source,
                _together({record.state for record in own}),
                stored=sum(f.stored for f in facts),
                listed=sum(listed) if whole else None,
                missing=sum(f.missing or 0 for f in facts) if whole else None,
                known=known.get(source, 0),
            )
        )
    return tuple(result)


def _together(states: set[CollectionState]) -> CollectionState:
    if len(states) == 1:
        return next(iter(states))
    if states & {CollectionState.complete, CollectionState.partial}:
        return CollectionState.partial
    return CollectionState.not_collected


def _state(walk: WalkFacts) -> CollectionState:
    if not walk.tracked:
        return CollectionState.unknown
    if walk.completed_at is not None and not walk.missing:
        return CollectionState.complete
    # Releases that came some other way do not make a listing begun.
    if walk.started or walk.completed_at is not None:
        return CollectionState.partial
    return CollectionState.partial if walk.stored else CollectionState.not_collected


@dataclass(frozen=True, slots=True)
class LibraryRelation:
    """What of the Spotify library an artist or label is part of, and was at earlier scans."""

    followed: bool = False
    saved_albums: int = 0
    saved_tracks: int = 0
    followed_before: bool = False
    saved_albums_before: int = 0
    saved_tracks_before: int = 0


@dataclass(frozen=True, slots=True)
class EntryItem:
    """An artist or label in a list. ``releases`` counts groups credited to it."""

    entry: Named
    added_at: datetime
    releases: int
    collected: Collected
    library: LibraryRelation
    coverage: tuple[SourceCoverage, ...] = ()
    marks: Marks = field(default_factory=Marks)


@dataclass(frozen=True, slots=True)
class ReleaseFilter:
    query: str | None = None
    source: CatalogSource | None = None
    saved: bool | None = None
    # An edition was a saved album at an earlier scan and none is now.
    saved_before: bool | None = None
    type: ReleaseType | None = None
    year_from: int | None = None
    year_to: int | None = None
    artist_id: int | None = None
    # With ``artist_id``: what it is credited on, or only heard on.
    role: CreditRole | None = None
    label_id: int | None = None
    own: OwnFilter = field(default_factory=OwnFilter)


@dataclass(frozen=True, slots=True)
class ReleaseItem(Stamped):
    """A release group: an album as a work."""

    id: int
    title: str
    type: ReleaseType
    year: int | None
    added_at: datetime
    artists: tuple[Named, ...]
    editions: int
    saved: bool
    stamp: Stamp
    marks: Marks = field(default_factory=Marks)


@dataclass(frozen=True, slots=True)
class TaskMention:
    """A run that saw a source record."""

    id: str
    kind: str
    role: str
    first_seen_at: datetime
    last_seen_at: datetime


@dataclass(frozen=True, slots=True)
class KeyPair:
    """The two records a decision is about."""

    kind: CatalogKind
    first: SourceKey
    second: SourceKey


@dataclass(frozen=True, slots=True)
class LinkRecord:
    """A source record of an entry, or with ``status`` pending one that might belong to it.

    ``matched`` is what it was matched with; the pair is what a decision names. A record the
    entry started from has none, and so cannot be taken apart from it.
    """

    kind: CatalogKind
    key: SourceKey
    method: str
    confidence: float
    status: str
    matched: SourceKey | None = None
    name: str = ""
    url: str | None = None
    fetched_at: datetime | None = None
    first_seen_at: datetime | None = None
    tasks: tuple[TaskMention, ...] = ()

    @property
    def decide(self) -> KeyPair | None:
        """What rejecting takes apart, or confirming joins."""
        return KeyPair(self.kind, self.key, self.matched) if self.matched else None


@dataclass(frozen=True, slots=True)
class EntryFacts:
    """Everything stored about one artist or label, before anything is made of it."""

    entry: Named
    added_at: datetime
    release_counts: Mapping[ReleaseType, int]
    appearances: int
    library: LibraryRelation
    links: tuple[LinkRecord, ...]
    walks: tuple[WalkFacts, ...]
    known: Mapping[CatalogSource, int]


@dataclass(frozen=True, slots=True)
class EntryDetail:
    facts: EntryFacts
    completeness: tuple[Completeness, ...]


@dataclass(frozen=True, slots=True)
class Collaborator:
    entry: Named
    shared_releases: int
    shared_tracks: int


@dataclass(frozen=True, slots=True)
class LabelArtist:
    entry: Named
    releases: int


@dataclass(frozen=True, slots=True)
class RecordTrack:
    """A track as one source lists it. ``number`` is the place as the source writes it."""

    position: int
    number: str
    title: str
    duration_ms: int | None = None
    isrc: str | None = None
    artists: tuple[Named, ...] = ()
    track_id: int | None = None
    # To play it; only a track listed by Spotify has one.
    spotify_id: str | None = None


@dataclass(frozen=True, slots=True)
class RecordCredit:
    """A guest or technical credit; ``tracks`` says which, as Discogs writes it."""

    name: str
    role: str
    tracks: str = ""


@dataclass(frozen=True, slots=True)
class EditionRecord:
    """One source's description of an edition."""

    key: SourceKey
    url: str | None
    fetched_at: datetime | None
    tracks: tuple[RecordTrack, ...] = ()
    credits: tuple[RecordCredit, ...] = ()


@dataclass(frozen=True, slots=True)
class EditionLabelRef:
    label: Named
    catno: str
    source: CatalogSource


@dataclass(frozen=True, slots=True)
class Edition(Stamped):
    id: int
    title: str
    year: int | None
    released: str | None
    barcode: str | None
    country: str | None
    formats: tuple[str, ...]
    popularity: int | None
    cover_url: str | None
    buy_url: str | None
    tags: tuple[str, ...]
    added_at: datetime
    labels: tuple[EditionLabelRef, ...]
    records: tuple[EditionRecord, ...]
    stamp: Stamp


@dataclass(frozen=True, slots=True)
class ReleaseDetail:
    release: ReleaseItem
    appearances: tuple[Named, ...]
    # At most a bounded number of them; ``release.editions`` counts all.
    editions: tuple[Edition, ...]
    links: tuple[LinkRecord, ...]


@dataclass(frozen=True, slots=True)
class TrackItem:
    """A recording of Spotify and Bandcamp; no Discogs data is in it."""

    id: int
    source: CatalogSource
    title: str
    artists: tuple[str, ...]
    duration_ms: int | None
    isrc: str | None
    explicit: bool | None
    year: int | None
    release_title: str | None
    cover_url: str | None
    added_at: datetime
    marks: Marks = field(default_factory=Marks)


@dataclass(frozen=True, slots=True)
class TrackSource:
    key: SourceKey
    method: str
    url: str | None
    fetched_at: datetime | None


@dataclass(frozen=True, slots=True)
class TrackAppearance:
    """A release that lists the recording. ``group_id`` is what ``releases`` are asked by."""

    source: CatalogSource
    release_key: str
    release_id: int
    group_id: int
    title: str
    type: ReleaseType
    released: str | None
    position: int
    disc_number: int
    track_number: int
    cover_url: str | None
    url: str | None


@dataclass(frozen=True, slots=True)
class TrackDetail:
    track: TrackItem
    # The credited artists the catalog knows, to go on from.
    artist_entries: tuple[Named, ...]
    tags: tuple[str, ...]
    labels: tuple[str, ...]
    sources: tuple[TrackSource, ...]
    appearances: tuple[TrackAppearance, ...]


@dataclass(frozen=True, slots=True)
class SideRelease:
    """A release group as a hint of what one side of a suggestion has."""

    id: int
    title: str
    type: ReleaseType
    year: int | None
    artists: str


@dataclass(frozen=True, slots=True)
class SideTrack:
    number: str
    title: str
    duration_ms: int | None


@dataclass(frozen=True, slots=True)
class MatchSide(Stamped):
    """What helps to tell whether a source record is the same as another one.

    It describes the entry the record belongs to now, which a confirmation would join with the
    other one. Of an artist or label the releases are a sample, the latest first; of a release
    the editions, labels and barcodes are all its own and ``tracks`` are those the record's source
    lists. ``stamp`` dates the Discogs data.
    """

    entry_id: int
    name: str
    stamp: Stamp
    releases: int = 0
    sample: tuple[SideRelease, ...] = ()
    artists: tuple[str, ...] = ()
    labels: tuple[str, ...] = ()
    countries: tuple[str, ...] = ()
    formats: tuple[str, ...] = ()
    barcodes: tuple[str, ...] = ()
    type: ReleaseType | None = None
    year: int | None = None
    editions: int = 0
    tracks: tuple[SideTrack, ...] = ()


@dataclass(frozen=True, slots=True)
class SearchResults:
    """The best matches of each kind, exact and beginning names first."""

    artists: Sequence[Named] = ()
    labels: Sequence[Named] = ()
    releases: Sequence[ReleaseItem] = ()
    tracks: Sequence[TrackItem] = ()


@dataclass(frozen=True, slots=True)
class LibrarySummary:
    """How much of the Spotify library there is now, and how much of it is collected.

    The ``former_*`` numbers count what an earlier scan saw and is not in the library now.
    """

    followed_artists: int = 0
    followed_artists_walked: int = 0
    saved_albums: int = 0
    saved_albums_stored: int = 0
    saved_tracks: int = 0
    playlists: int = 0
    playlists_current: int = 0
    former_followed_artists: int = 0
    former_saved_albums: int = 0
    former_saved_tracks: int = 0
    former_playlists: int = 0


@dataclass(frozen=True, slots=True)
class FollowedArtist:
    spotify_id: str
    name: str
    url: str | None
    since: datetime
    artist_id: int | None
    # When its whole catalogue was last walked.
    collected_at: datetime | None
    releases_stored: int


@dataclass(frozen=True, slots=True)
class SavedAlbum:
    spotify_id: str
    title: str
    artists: tuple[str, ...]
    added_at: datetime
    group_id: int | None
    total_tracks: int
    tracks_stored: int
    cover_url: str | None
    url: str | None


@dataclass(frozen=True, slots=True)
class LibraryTrack:
    """A saved track, or a place in a playlist (``position``, and ``added_at`` if known)."""

    spotify_id: str
    title: str
    artists: tuple[str, ...]
    album: str
    duration_ms: int | None
    isrc: str | None
    url: str | None
    added_at: datetime | None
    track_id: int | None
    position: int | None = None


@dataclass(frozen=True, slots=True)
class Playlist:
    """``own`` is ``None`` when no run has said who the user is.

    ``items_current`` says that the tracks stored are those of the newest version seen.
    """

    spotify_id: str
    name: str
    owner_name: str | None
    own: bool | None
    total_tracks: int
    tracks_stored: int
    items_current: bool
    cover_url: str | None
    url: str | None


@dataclass(frozen=True, slots=True)
class RawRecord:
    """A stored response. ``data`` is ``None`` when it is too large to give out."""

    endpoint: str
    fetched_at: datetime
    size: int
    data: object = None
    truncated: bool = False


@dataclass(frozen=True, slots=True)
class TableSize:
    schema: str
    name: str
    # Estimated by the database, ``None`` before it has looked at the table.
    rows: int | None
    bytes: int


@dataclass(frozen=True, slots=True)
class Entries:
    """Exact numbers of what the catalog lists."""

    artists: int = 0
    labels: int = 0
    releases: int = 0
    tracks: int = 0


@dataclass(frozen=True, slots=True)
class Growth:
    """How many entries of a kind were first seen lately."""

    last_7_days: int = 0
    last_30_days: int = 0


@dataclass(frozen=True, slots=True)
class Statistics:
    database_bytes: int
    tables: tuple[TableSize, ...]
    # Exact numbers of source records in the catalog, per kind.
    records: Mapping[CatalogKind, Mapping[CatalogSource, int]] = field(default_factory=dict)
    entries: Entries = field(default_factory=Entries)
    # Of artists, labels and releases; tracks do not keep when they were first seen.
    added: Mapping[CatalogKind, Growth] = field(default_factory=dict)
