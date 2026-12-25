"""Domain entities. Plain, immutable, and free of any I/O or framework types."""

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID


class AlbumGroup(StrEnum):
    """Relationship between an artist and a release, from ``/artists/{id}/albums``."""

    album = "album"
    single = "single"
    compilation = "compilation"
    appears_on = "appears_on"


class AlbumType(StrEnum):
    album = "album"
    single = "single"
    compilation = "compilation"


class ReleaseDatePrecision(StrEnum):
    year = "year"
    month = "month"
    day = "day"


class RestrictionReason(StrEnum):
    market = "market"
    product = "product"
    explicit = "explicit"
    unknown = "unknown"


class EntityType(StrEnum):
    artist = "artist"
    album = "album"
    track = "track"
    playlist = "playlist"


class DataSource(StrEnum):
    """Where an entity's identity came from. Adding one is a member plus an ALTER TYPE.

    Only ``spotify`` is scraped today; the others exist so the schema and its constraints
    are exercised as the multi-source model they are meant to be.
    """

    spotify = "spotify"
    musicbrainz = "musicbrainz"
    discogs = "discogs"


class TaskStatus(StrEnum):
    running = "running"
    succeeded = "succeeded"
    partial = "partial"
    failed = "failed"


class TaskSource(StrEnum):
    """Whose data a task works on. ``catalog`` is the build that joins the others."""

    spotify = "spotify"
    discogs = "discogs"
    bandcamp = "bandcamp"
    catalog = "catalog"


class TaskKind(StrEnum):
    """What a task was asked to do. ``TASK_KINDS`` says which source knows which kind.

    Adding a kind is one member, its place in ``TASK_KINDS`` and a migration of the CHECK.
    """

    artist_catalog = "artist_catalog"
    followed_artists = "followed_artists"
    saved_tracks = "saved_tracks"
    saved_albums = "saved_albums"
    my_playlists = "my_playlists"
    playlist = "playlist"
    deepen = "deepen"
    label = "label"
    account = "account"
    release = "release"
    artist = "artist"
    catalog_build = "catalog_build"


TASK_KINDS: Mapping[TaskSource, tuple[TaskKind, ...]] = {
    TaskSource.spotify: (
        TaskKind.artist_catalog,
        TaskKind.followed_artists,
        TaskKind.saved_tracks,
        TaskKind.saved_albums,
        TaskKind.my_playlists,
        TaskKind.playlist,
        TaskKind.deepen,
        TaskKind.label,
    ),
    TaskSource.discogs: (TaskKind.artist_catalog, TaskKind.label),
    TaskSource.bandcamp: (TaskKind.account, TaskKind.release, TaskKind.artist, TaskKind.label),
    TaskSource.catalog: (TaskKind.catalog_build,),
}


class DeepScope(StrEnum):
    """Which credited artists of a collection deserve a full catalog scrape.

    ``primary`` is the first credit on an album or track — the act it is released under.
    ``all`` adds every other credit, so features and album collaborators come too.
    """

    primary = "primary"
    all = "all"


class TaskEntityRole(StrEnum):
    """Why a task is linked to an entity.

    ``target`` is what the task was pointed at, ``member`` an item of the collection it
    enumerated (a liked track, a followed artist), and ``discovered`` anything pulled in
    transitively — credits, an album walked from an artist, a track inside a playlist.
    """

    target = "target"
    member = "member"
    discovered = "discovered"


@dataclass(frozen=True, slots=True)
class Image:
    url: str
    width: int | None = None
    height: int | None = None


@dataclass(frozen=True, slots=True)
class Copyright:
    text: str
    type: str


@dataclass(frozen=True, slots=True)
class ExternalIds:
    isrc: str | None = None
    ean: str | None = None
    upc: str | None = None


@dataclass(frozen=True, slots=True)
class SourceId:
    """An entity's identity at one provider, plus that provider's links to it.

    Always known: it is what the API answers with. Entities are written by ``SourceId`` and
    never by their internal ``id``, which the store assigns.
    """

    value: str
    source: DataSource = DataSource.spotify
    uri: str | None = None
    href: str | None = None
    external_url: str | None = None

    @property
    def key(self) -> tuple[DataSource, str]:
        return self.source, self.value


@dataclass(frozen=True, slots=True)
class ArtistCredit:
    """A credited artist as embedded in album and track payloads."""

    source_id: SourceId
    name: str
    id: int | None = None


@dataclass(frozen=True, slots=True)
class Artist:
    """``id`` is the internal key: ``None`` until stored, always set on reads."""

    source_id: SourceId
    name: str
    id: int | None = None
    # True while only the identity and name are known, with no full fetch behind them.
    is_stub: bool = False
    popularity: int | None = None
    followers_total: int | None = None
    genres: tuple[str, ...] = ()
    images: tuple[Image, ...] = ()

    fetched_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Album:
    """``id`` is the internal key: ``None`` until stored, always set on reads."""

    source_id: SourceId
    name: str
    album_type: AlbumType
    total_tracks: int
    id: int | None = None
    release_date_raw: str | None = None
    release_date: date | None = None
    release_date_precision: ReleaseDatePrecision | None = None
    label: str | None = None
    popularity: int | None = None
    restriction_reason: RestrictionReason | None = None
    external_ids: ExternalIds = field(default_factory=ExternalIds)
    images: tuple[Image, ...] = ()
    artists: tuple[ArtistCredit, ...] = ()
    copyrights: tuple[Copyright, ...] = ()
    available_markets: tuple[str, ...] = ()
    # The tracks a full album payload carries inline, capped at one page by the provider.
    # Empty on a simplified album, which lists no tracks at all.
    tracks: tuple[Track, ...] = ()
    # What the provider says the inline page is a part of, so a caller knows to page on.
    tracks_total: int | None = None

    fetched_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class AlbumTrackLink:
    """An album lists a track. A number is ``None`` where the payload did not carry it."""

    album_source_id: SourceId
    track_source_id: SourceId
    disc_number: int | None
    track_number: int | None


@dataclass(frozen=True, slots=True)
class Track:
    """``id`` is the internal key: ``None`` until stored, always set on reads."""

    source_id: SourceId
    album_source_id: SourceId
    name: str
    id: int | None = None
    present_fields: frozenset[str] | None = None
    album_id: int | None = None
    disc_number: int = 1
    track_number: int = 1
    duration_ms: int = 0
    explicit: bool = False
    is_local: bool = False
    is_playable: bool | None = None
    restriction_reason: RestrictionReason | None = None
    popularity: int | None = None
    preview_url: str | None = None
    external_ids: ExternalIds = field(default_factory=ExternalIds)
    artists: tuple[ArtistCredit, ...] = ()
    available_markets: tuple[str, ...] = ()
    # Relinking can point outside the scraped set, so this stays a provider id.
    linked_from_id: str | None = None
    # The album as the provider described it inline. Absent on the simplified tracks that
    # /albums/{id}/tracks returns, where only the identifier is known.
    album: Album | None = None

    fetched_at: datetime | None = None

    @property
    def album_link(self) -> AlbumTrackLink:
        known = self.present_fields
        return AlbumTrackLink(
            album_source_id=self.album_source_id,
            track_source_id=self.source_id,
            disc_number=self.disc_number if known is None or "disc_number" in known else None,
            track_number=self.track_number if known is None or "track_number" in known else None,
        )


@dataclass(frozen=True, slots=True)
class PlaylistTrack:
    """A track at a position in a playlist, with how it got there."""

    track: Track
    position: int
    raw: RawPayload
    added_at: datetime | None = None
    added_by_id: str | None = None
    is_local: bool = False


@dataclass(frozen=True, slots=True)
class Playlist:
    """``id`` is the internal key: ``None`` until stored, always set on reads."""

    source_id: SourceId
    name: str
    id: int | None = None
    description: str | None = None
    owner_id: str | None = None
    owner_name: str | None = None
    public: bool | None = None
    collaborative: bool = False
    snapshot_id: str | None = None
    total_tracks: int = 0
    images: tuple[Image, ...] = ()

    fetched_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class SearchPage:
    """One page of search hits, as identifiers only.

    A search answers with simplified objects, so a hit is a candidate to be fetched rather
    than an entity. ``truncated`` says the walk reached as far as the provider will page,
    so there may be more hits that cannot be asked for.

    There is no count here on purpose: Spotify's ``total`` for a search is a lower bound
    that grows as you page (10, then 100, then 233 for one real label), so the only honest
    end of a result set is the first empty page.
    """

    source_ids: tuple[SourceId, ...]
    truncated: bool = False


@dataclass(frozen=True, slots=True)
class ArtistAlbumLink:
    """Edge from ``/artists/{id}/albums``, carrying the ``album_group`` qualifier."""

    artist_source_id: SourceId
    album_source_id: SourceId
    album_group: AlbumGroup


@dataclass(frozen=True, slots=True)
class RawPayload:
    entity_type: EntityType
    entity_source_id: SourceId
    endpoint: str
    payload: dict[str, Any]
    fetched_at: datetime
    row_id: int | None = None


@dataclass(frozen=True, slots=True)
class Fetched[T]:
    """A domain object paired with the raw API response it was parsed from."""

    value: T
    raw: RawPayload


@dataclass(frozen=True, slots=True)
class SavedItem[T]:
    """A library entry: the entity plus when it entered the collection."""

    value: T
    raw: RawPayload
    added_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class ReleaseSummary:
    """Read model: one row per stored release of an artist. Internal ids are always set."""

    album_id: int
    album_source_id: str
    name: str
    album_type: AlbumType
    album_group: AlbumGroup
    release_date: date | None
    total_tracks: int
    tracks_stored: int
    source: DataSource = DataSource.spotify


@dataclass(frozen=True, slots=True)
class CatalogShape:
    """How large a walked artist turns out to be, measured rather than assumed."""

    walked_artists: int
    album_edges: int
    # Pages it took to list the albums. A group is listed by itself, and an empty one costs a page.
    listing_requests: int

    @property
    def albums_per_artist(self) -> float | None:
        """``None`` until something has been walked: there is nothing to average yet."""
        if self.album_edges == 0:
            return None
        return self.album_edges / self.walked_artists


@dataclass(frozen=True, slots=True)
class RateLimit:
    """A refusal, remembered. The only evidence there is about the allowance."""

    endpoint_group: str
    endpoint: str
    resets_at: datetime
    observed_at: datetime


@dataclass(frozen=True, slots=True)
class LibraryStatus:
    """Read model: how much of the library is stored."""

    playlists: int
    playlists_fresh: int
    playlist_tracks: int
    artists: int
    artists_fetched: int
    albums: int
    tracks: int

    @property
    def playlists_stale(self) -> int:
        return self.playlists - self.playlists_fresh

    @property
    def artists_never_fetched(self) -> int:
        return self.artists - self.artists_fetched


@dataclass(slots=True)
class ScrapeTask:
    """One unit of work. ``target`` and ``params`` are interpreted per ``source`` and ``kind``."""

    id: UUID
    kind: TaskKind
    status: TaskStatus
    started_at: datetime
    target: str | None = None
    params: dict[str, Any] = field(default_factory=dict)
    parent_id: UUID | None = None
    finished_at: datetime | None = None
    counters: dict[str, int] = field(default_factory=dict)
    attempt_counters: dict[str, int] = field(default_factory=dict)
    error: str | None = None
    source: TaskSource = TaskSource.spotify


@dataclass(frozen=True, slots=True)
class TaskListFilter:
    """Optional predicates for browsing the local task history."""

    sources: tuple[TaskSource, ...] = ()
    statuses: tuple[TaskStatus, ...] = ()
    kinds: tuple[TaskKind, ...] = ()
    target: str | None = None
    since: datetime | None = None
    until: datetime | None = None


@dataclass(frozen=True, slots=True)
class EntityLink:
    """One entity a task saw, with why it saw it and when it entered the collection."""

    source_id: SourceId
    role: TaskEntityRole = TaskEntityRole.discovered
    added_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class SourceEntityLink:
    """Like ``EntityLink``, for a source whose entities are keyed by its own numeric ids."""

    entity_type: StrEnum
    entity_id: int
    role: TaskEntityRole = TaskEntityRole.discovered


@dataclass(frozen=True, slots=True)
class TaskEntityLink:
    """Provenance edge: this task saw this entity. Links accumulate across tasks."""

    task_id: UUID
    entity_type: EntityType
    entity_id: int
    role: TaskEntityRole
    first_seen_at: datetime
    last_seen_at: datetime
    added_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class TaskSummary:
    """Read model: a task, what it is linked to, and the subtasks it spawned."""

    task: ScrapeTask
    entity_counts: dict[str, int]
    children: list[ScrapeTask] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class CatalogProfile:
    market: str | None = None
    include_groups: tuple[AlbumGroup, ...] = (AlbumGroup.album, AlbumGroup.single)
    fetch_tracks: bool = True
    fetch_full_tracks: bool = False

    @property
    def key(self) -> str:
        return json.dumps(
            [
                self.market,
                sorted(set(self.include_groups)),
                self.fetch_tracks,
                self.fetch_full_tracks if self.fetch_tracks else False,
            ],
            separators=(",", ":"),
        )


DEFAULT_CATALOG_PROFILE = CatalogProfile()


@dataclass(frozen=True, slots=True)
class AlbumProfile:
    """How much of an album a fetch stored: the release alone, its tracks, or full tracks."""

    market: str | None = None
    fetch_tracks: bool = True
    fetch_full_tracks: bool = False

    @property
    def key(self) -> str:
        return self._key(self.fetch_tracks, self.fetch_full_tracks)

    @property
    def satisfied_by(self) -> tuple[str, ...]:
        """Keys of every fetch that stored at least as much as this one would."""
        keys = [self._key(True, True)]
        if not self.fetch_tracks or not self.fetch_full_tracks:
            keys.append(self._key(True, False))
        if not self.fetch_tracks:
            keys.append(self._key(False, False))
        return tuple(keys)

    def _key(self, tracks: bool, full_tracks: bool) -> str:
        return json.dumps([self.market, tracks, tracks and full_tracks], separators=(",", ":"))


@dataclass(frozen=True, slots=True)
class CompletedAlbum:
    """An album that need not be fetched, with the field a label search confirms it by."""

    source_id: SourceId
    label: str | None = None


@dataclass(frozen=True, slots=True)
class ArtistReference:
    """Either a resolved Spotify ID or a free-text name to search for."""

    artist_id: str | None = None
    query: str | None = None


@dataclass(frozen=True, slots=True)
class RawCursor:
    fetched_at: datetime
    row_id: int


@dataclass(frozen=True, slots=True)
class PlaylistFilter:
    """Which playlists artists are taken from, going by what the playlists hold now."""

    owner_id: str | None = None
    playlist_id: str | None = None


@dataclass(frozen=True, slots=True)
class ArtistCandidate:
    internal_id: int
    source_id: SourceId
