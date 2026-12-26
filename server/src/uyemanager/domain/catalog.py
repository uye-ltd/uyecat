"""The unified catalog: what the sources say, and what was decided about it.

``SourceKey`` is the identity used everywhere here. Its ``key`` is stable text that does not
depend on any surrogate id of ours:

========  =====================  ==============================================
kind      source                 key
========  =====================  ==============================================
artist    spotify, discogs       provider id
artist    bandcamp               ``{account_id}:{normalized credit}``
label     spotify                normalized label text
label     discogs                provider id
label     bandcamp               ``account:{id}`` or ``name:{normalized text}``
group     spotify                album id
group     discogs                ``master:{id}`` or ``release:{id}``
group     bandcamp               ``{item_type}:{id}``
release   spotify, discogs       provider id
release   bandcamp               ``{item_type}:{id}``
track     spotify                provider id
track     bandcamp               ``track:{id}``, or ``album:{id}:{sequence}`` for a
                                 track without an id
========  =====================  ==============================================
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import NamedTuple


class CatalogSource(StrEnum):
    """Sources that feed the catalog. Text in the database, not the ``data_source`` enum."""

    spotify = "spotify"
    discogs = "discogs"
    bandcamp = "bandcamp"


# Which source's wording, credits and ids come first.
SOURCE_PRIORITY: Mapping[CatalogSource, int] = {
    CatalogSource.discogs: 0,
    CatalogSource.spotify: 1,
    CatalogSource.bandcamp: 2,
}


class CatalogKind(StrEnum):
    artist = "artist"
    label = "label"
    group = "group"
    release = "release"


class ReleaseType(StrEnum):
    album = "album"
    ep = "ep"
    single = "single"
    # A single or an EP: Spotify calls both "single".
    short = "short"
    compilation = "compilation"
    unknown = "unknown"


class CreditRole(StrEnum):
    main = "main"
    appearance = "appearance"


class LinkStatus(StrEnum):
    """``pending`` is a suggestion: it never joins two entities."""

    auto = "auto"
    pending = "pending"
    confirmed = "confirmed"


class MatchMethod(StrEnum):
    """Why two source entities were linked or proposed."""

    origin = "origin"
    decision = "decision"
    barcode = "barcode"
    shared_release = "shared_release"
    shared_titles = "shared_titles"
    artist_title_year = "artist_title_year"
    name = "name"
    # Tracks only.
    isrc = "isrc"
    artist_title_duration = "artist_title_duration"


CONFIDENCE: Mapping[MatchMethod, float] = {
    MatchMethod.origin: 1.0,
    MatchMethod.decision: 1.0,
    MatchMethod.barcode: 0.95,
    MatchMethod.shared_release: 0.9,
    MatchMethod.shared_titles: 0.85,
    MatchMethod.artist_title_year: 0.85,
    MatchMethod.name: 0.3,
    MatchMethod.isrc: 0.95,
    MatchMethod.artist_title_duration: 0.9,
}
# A rule that fired but was refused, as ambiguous or contradicted, is worth a look, not trust.
PENDING_CONFIDENCE = 0.5


class SourceKey(NamedTuple):
    source: CatalogSource
    key: str


class Decision(StrEnum):
    confirm = "confirm"
    reject = "reject"


@dataclass(frozen=True, slots=True)
class MatchDecision:
    """The user's word on one pair. The pair is unordered and stored sorted; see ``of``."""

    kind: CatalogKind
    left: SourceKey
    right: SourceKey
    decision: Decision

    @classmethod
    def of(
        cls, kind: CatalogKind, first: SourceKey, second: SourceKey, decision: Decision
    ) -> MatchDecision:
        """Build a decision with its pair in the canonical order the table requires."""
        left, right = sorted((first, second))
        return cls(kind, left, right, decision)


class DecisionChange(StrEnum):
    """What storing or removing a decision did."""

    recorded = "recorded"
    changed = "changed"
    unchanged = "unchanged"
    removed = "removed"
    absent = "absent"


@dataclass(frozen=True, slots=True)
class PendingPair:
    """A suggestion of the last build nobody has decided on yet."""

    kind: CatalogKind
    first: SourceKey
    second: SourceKey
    method: MatchMethod
    confidence: float


@dataclass(frozen=True, slots=True)
class SourceInfo:
    """What is shown about an entity of a source.

    ``fetched_at`` is given for Discogs, whose data is only ever shown with it.
    """

    name: str
    artists: str = ""
    year: int | None = None
    url: str | None = None
    fetched_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class StoredDecision:
    """A decision as it is stored. ``applied`` says that a build has run since."""

    decision: MatchDecision
    decided_at: datetime
    applied: bool


@dataclass(frozen=True, slots=True)
class SourceArtist:
    """``names`` are comparison keys: the name and, on Discogs, its variations in credits."""

    key: SourceKey
    name: str
    names: frozenset[str]


@dataclass(frozen=True, slots=True)
class SourceLabel:
    key: SourceKey
    name: str
    name_key: str


@dataclass(frozen=True, slots=True)
class Credit:
    """A credited artist. ``artist`` is ``None`` when the credit points at no entity."""

    name: str
    artist: SourceKey | None = None


@dataclass(frozen=True, slots=True)
class EditionLabel:
    label: SourceKey
    catno: str = ""


@dataclass(frozen=True, slots=True)
class SourceEdition:
    """One release as one source describes it; ``work`` is the group key it belongs to."""

    key: SourceKey
    work: SourceKey
    title: str
    year: int | None = None
    type: ReleaseType = ReleaseType.unknown
    barcodes: tuple[str, ...] = ()
    credits: tuple[Credit, ...] = ()
    labels: tuple[EditionLabel, ...] = ()
    # Artists heard on the release but not credited for it.
    appearances: tuple[Credit, ...] = ()


@dataclass(frozen=True, slots=True)
class SourceMaster:
    title: str = ""
    year: int | None = None


@dataclass(slots=True)
class SourceSnapshot:
    """Everything the matching needs, read from the source schemas at one moment."""

    artists: dict[SourceKey, SourceArtist] = field(default_factory=dict)
    labels: dict[SourceKey, SourceLabel] = field(default_factory=dict)
    editions: dict[SourceKey, SourceEdition] = field(default_factory=dict)
    masters: dict[SourceKey, SourceMaster] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class CatalogEntity:
    id: int
    name: str


@dataclass(frozen=True, slots=True)
class CatalogGroup:
    id: int
    title: str
    type: ReleaseType
    year: int | None


@dataclass(frozen=True, slots=True)
class CatalogGroupArtist:
    """A credit of a group. ``artist_id`` is ``None`` for "Various" and the like."""

    group_id: int
    position: int
    artist_id: int | None
    name: str
    role: CreditRole = CreditRole.main


@dataclass(frozen=True, slots=True)
class CatalogRelease:
    """``origins`` is the one edition per source that the source-owned columns are read from."""

    id: int
    group_id: int
    title: str
    year: int | None
    barcode: str | None
    origins: Mapping[CatalogSource, str]


@dataclass(frozen=True, slots=True)
class CatalogReleaseLabel:
    release_id: int
    position: int
    label_id: int
    catno: str
    source: CatalogSource


@dataclass(frozen=True, slots=True)
class CatalogLink:
    """``source_key`` belongs to ``entity_id``, or might (``pending``).

    ``matched`` is the source entity the link was made with. For a pending link the pair
    ``(source_key, matched)`` is exactly what a ``MatchDecision`` about it would name.
    """

    source_key: SourceKey
    entity_id: int
    method: MatchMethod
    confidence: float
    status: LinkStatus
    matched: SourceKey | None = None


@dataclass(frozen=True, slots=True)
class TrackRelease:
    """A release that lists tracks, with what the matching has worked out about it.

    ``label`` and ``label_key`` are empty when the release names no real label.
    """

    key: SourceKey
    release_id: int
    group_id: int
    type: ReleaseType
    year: int | None
    label: str = ""
    label_key: str = ""


class SourceMention(NamedTuple):
    """A release that names an entity which is only a text, so has no history of its own."""

    kind: CatalogKind
    source_key: SourceKey
    release: SourceKey


class TrackAssignment(NamedTuple):
    """One source track placed in a recording. ``cluster`` only numbers the recordings.

    ``method`` is ``None`` for a track that was joined with nothing.
    """

    cluster: int
    key: SourceKey
    method: MatchMethod | None
    isrc: str | None


class TrackClaim(NamedTuple):
    """A source track of a recording that has to compete for its catalog id."""

    cluster: int
    key: SourceKey
    previous_id: int | None


@dataclass(frozen=True, slots=True)
class CatalogContent:
    """The whole catalog, ready to be written."""

    artists: tuple[CatalogEntity, ...]
    labels: tuple[CatalogEntity, ...]
    groups: tuple[CatalogGroup, ...]
    releases: tuple[CatalogRelease, ...]
    group_artists: tuple[CatalogGroupArtist, ...]
    release_labels: tuple[CatalogReleaseLabel, ...]
    links: Mapping[CatalogKind, tuple[CatalogLink, ...]]
    mentions: tuple[SourceMention, ...] = ()


@dataclass(frozen=True, slots=True)
class BuildState:
    """What the database knows about the last successful build, and what was written since.

    ``changed`` names sources, or ``decisions``.
    """

    rules_version: int | None = None
    built_at: datetime | None = None
    changed: frozenset[str] = frozenset()
