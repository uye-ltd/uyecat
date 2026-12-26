"""The collection as the interface gets it. Source keys are written ``source:key``.

Whatever has names that may come from Discogs says so: ``sources`` lists who is behind it,
and ``discogs_fetched_at`` when the oldest of its Discogs data was fetched.
"""

from datetime import datetime
from typing import Annotated, Literal, cast

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

from uyemanager.api.v1.schemas.common import (
    SourceName,
)
from uyemanager.domain.browse import (
    Collected,
    CollectionState,
    EntryDetail,
)
from uyemanager.domain.catalog import (
    CatalogKind,
    SourceKey,
)
from uyemanager.domain.source_keys import (
    format_source_key,
)
from uyemanager.jobs.models import (
    Goal,
)


def _key_text(value: object) -> object:
    return format_source_key(value) if isinstance(value, SourceKey) else value


KeyText = Annotated[str, BeforeValidator(_key_text)]
ReleaseKind = Literal["album", "ep", "single", "compilation", "unknown"]


class Read(BaseModel):
    """Built from what a use case returns, attribute by attribute."""

    model_config = ConfigDict(from_attributes=True)


class Sourced(Read):
    sources: list[SourceName] = Field(description="Who the data comes from")
    discogs_fetched_at: datetime | None = Field(
        description="Set when Discogs is among them: how old its data is"
    )


class NamedOut(Sourced):
    id: int | None = Field(description="Null for a credit that names no artist of the catalog")
    name: str


class PageOut[T](Read):
    items: list[T]
    next_cursor: str | None = Field(
        description="Pass it to get what follows; null on the last page"
    )


class LibraryRelationOut(Read):
    """The `_before` fields count what an earlier scan saw and is not in the library now."""

    followed: bool
    saved_albums: int
    saved_tracks: int
    followed_before: bool
    saved_albums_before: int
    saved_tracks_before: int


class SourceCoverageOut(Read):
    source: SourceName
    state: CollectionState
    stored: int = Field(description="Releases stored of it")
    listed: int | None = Field(description="Null unless every record of it has a listing")
    missing: int | None = Field(description="Listed but not fetched yet")
    known: int = Field(description="Releases of the catalog it has a record of, however they came")


class MarksOut(Read):
    """What the user's own data says of an entry, in short; ``curation-show`` has the note."""

    favourite: bool
    hidden: bool
    tags: list[str]
    noted: bool = Field(description="It has a note")


class EntryOut(Read):
    marks: MarksOut
    entry: NamedOut
    added_at: datetime
    releases: int = Field(description="Release groups credited to it")
    collected: Collected = Field(description="How many of its linked sources are walked")
    library: LibraryRelationOut
    coverage: list[SourceCoverageOut] = Field(description="One per source")


class EntryPage(PageOut[EntryOut]):
    pass


class TaskMentionOut(Read):
    id: str
    kind: str
    role: str
    first_seen_at: datetime
    last_seen_at: datetime


class DecisionPair(Read):
    """What a decision about a link names: the body of ``matches-decide`` without the word."""

    kind: CatalogKind
    first: KeyText
    second: KeyText


class LinkOut(Read):
    """A source record of an entry; with status ``pending`` one that might belong to it."""

    kind: CatalogKind
    key: KeyText
    name: str
    url: str | None
    fetched_at: datetime | None
    first_seen_at: datetime | None
    tasks: list[TaskMentionOut] = Field(description="The newest runs that saw the record")
    method: str = Field(description="Why it is here; origin when the entry started from it")
    confidence: float
    status: str = Field(description="auto, confirmed or pending")
    matched: KeyText | None = Field(description="What it was matched with")
    decide: DecisionPair | None = Field(
        description="Reject it to take the two apart, confirm a pending one to join them"
    )


class PrefillSubject(BaseModel):
    key: str
    name: str
    url: str


class JobPrefill(BaseModel):
    """What to start the form of a job with. Without a subject, ask ``preview-candidates``."""

    goal: Goal
    sources: list[SourceName]
    query: str
    subjects: dict[SourceName, PrefillSubject]


class CompletenessOut(BaseModel):
    source: SourceName
    state: CollectionState
    key: str | None = Field(description="The record this speaks of; null when unlinked")
    collected_at: datetime | None
    releases_stored: int | None
    releases_listed: int | None = Field(description="Null where the source keeps no listing")
    releases_missing: int | None = Field(description="Listed but not fetched yet")
    releases_known: int = Field(
        description="Releases of the catalog the source has a record of, however they came"
    )
    job: JobPrefill | None = Field(description="Null when there is nothing left to load")


class EntryDetailOut(BaseModel):
    entry: NamedOut
    added_at: datetime
    release_counts: dict[ReleaseKind, int] = Field(description="Release groups credited, by type")
    appearances: int = Field(description="Release groups it is only heard on")
    library: LibraryRelationOut
    links: list[LinkOut]
    completeness: list[CompletenessOut]

    @classmethod
    def of(cls, detail: EntryDetail, goal: Goal) -> EntryDetailOut:
        facts = detail.facts
        completeness = []
        for found in detail.completeness:
            walk = found.facts
            source = SourceName(found.source.value)
            job = None
            if found.state is not CollectionState.complete and (walk is None or walk.subject):
                subjects = {}
                if walk and walk.subject:
                    subjects[source] = PrefillSubject(
                        key=walk.subject, name=walk.name, url=walk.url or ""
                    )
                job = JobPrefill(
                    goal=goal, sources=[source], query=facts.entry.name, subjects=subjects
                )
            completeness.append(
                CompletenessOut(
                    source=source,
                    state=found.state,
                    key=format_source_key(walk.key) if walk else None,
                    collected_at=walk.completed_at if walk else None,
                    releases_stored=walk.stored if walk else None,
                    releases_listed=walk.listed if walk else None,
                    releases_missing=walk.missing if walk else None,
                    releases_known=facts.known.get(found.source, 0),
                    job=job,
                )
            )
        return cls(
            entry=NamedOut.model_validate(facts.entry),
            added_at=facts.added_at,
            release_counts={
                cast("ReleaseKind", kind.value): count
                for kind, count in facts.release_counts.items()
            },
            appearances=facts.appearances,
            library=LibraryRelationOut.model_validate(facts.library),
            links=[LinkOut.model_validate(record) for record in facts.links],
            completeness=completeness,
        )


class CollaboratorOut(Read):
    entry: NamedOut
    shared_releases: int = Field(description="Releases both are credited on as main artists")
    shared_tracks: int = Field(description="Spotify tracks both are credited on")


class CollaboratorPage(PageOut[CollaboratorOut]):
    pass


class LabelArtistOut(Read):
    entry: NamedOut
    releases: int


class LabelArtistPage(PageOut[LabelArtistOut]):
    pass


class ReleaseOut(Sourced):
    """A release group: an album as a work, whatever the number of its editions."""

    marks: MarksOut
    id: int
    title: str
    type: ReleaseKind
    year: int | None
    added_at: datetime
    artists: list[NamedOut]
    editions: int
    saved: bool = Field(description="An edition of it is a saved album")


class ReleasePage(PageOut[ReleaseOut]):
    pass


class NamedTrackArtist(Read):
    id: int | None
    name: str


class RecordTrackOut(Read):
    position: int
    number: str = Field(description="The place as the source writes it")
    title: str
    duration_ms: int | None
    isrc: str | None
    artists: list[NamedTrackArtist]
    track_id: int | None = Field(description="The recording; Discogs tracks have none")
    spotify_id: str | None = Field(description="The track at Spotify, to play it")


class RecordCreditOut(Read):
    name: str
    role: str
    tracks: str = Field(description="Which tracks, as Discogs writes it; empty for all")


class EditionRecordOut(Read):
    key: KeyText
    url: str | None
    fetched_at: datetime | None
    tracks: list[RecordTrackOut]
    credits: list[RecordCreditOut]


class EditionLabelOut(Read):
    label: NamedOut
    catno: str
    source: SourceName


class EditionOut(Sourced):
    id: int
    title: str
    year: int | None
    released: str | None
    barcode: str | None
    country: str | None
    formats: list[str]
    popularity: int | None
    cover_url: str | None
    buy_url: str | None
    tags: list[str]
    added_at: datetime
    labels: list[EditionLabelOut]
    records: list[EditionRecordOut] = Field(description="What each source says of this edition")


class ReleaseDetailOut(Read):
    release: ReleaseOut
    appearances: list[NamedOut]
    editions: list[EditionOut] = Field(
        description="The first 100 by year; `release.editions` counts all"
    )
    links: list[LinkOut] = Field(
        description="Why the records are one release, of kind group and release"
    )


class TrackOut(Read):
    marks: MarksOut
    id: int
    source: SourceName
    title: str
    artists: list[str]
    duration_ms: int | None
    isrc: str | None
    explicit: bool | None
    year: int | None
    release_title: str | None
    cover_url: str | None
    added_at: datetime


class TrackPage(PageOut[TrackOut]):
    pass


class TrackSourceOut(Read):
    key: KeyText
    method: str
    url: str | None
    fetched_at: datetime | None


class TrackAppearanceOut(Read):
    source: SourceName
    release_key: str
    release_id: int = Field(description="The edition")
    group_id: int = Field(description="The release it is an edition of")
    title: str
    type: ReleaseKind
    released: str | None
    position: int
    disc_number: int
    track_number: int
    cover_url: str | None
    url: str | None


class TrackDetailOut(Read):
    track: TrackOut
    artist_entries: list[NamedOut]
    tags: list[str]
    labels: list[str]
    sources: list[TrackSourceOut]
    appearances: list[TrackAppearanceOut]


class SearchOut(Read):
    artists: list[NamedOut]
    labels: list[NamedOut]
    releases: list[ReleaseOut]
    tracks: list[TrackOut]


class LookupOut(BaseModel):
    kind: CatalogKind
    id: int


class RawRecordOut(Read):
    endpoint: str
    fetched_at: datetime
    size: int = Field(description="Bytes")
    data: object = Field(description="Null when the record is too large to give out")
    truncated: bool


class RawRecords(BaseModel):
    key: str
    items: list[RawRecordOut]
