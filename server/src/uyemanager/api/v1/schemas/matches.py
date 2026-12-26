"""Suggested matches, and the user's decisions about them."""

from datetime import datetime
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from uyemanager.api.v1.schemas.browse import (
    KeyText,
    Read,
    ReleaseKind,
    Sourced,
)
from uyemanager.api.v1.schemas.status import (
    BuildOut,
)
from uyemanager.app.decide import (
    DecidedPage,
    DecisionReport,
    ReviewReport,
    ReviewSide,
)
from uyemanager.domain.catalog import (
    CatalogKind,
    Decision,
    DecisionChange,
    MatchMethod,
)
from uyemanager.jobs.build_queue import (
    BuildOverview,
)

SourceKeyText = Annotated[
    str, StringConstraints(min_length=3, max_length=500, pattern=r"^[^\x00]*$")
]


class SideOut(BaseModel):
    """One half of a pair. Name, artists and year are null for a record that is gone."""

    key: KeyText
    url: str | None
    name: str | None
    artists: str | None
    year: int | None
    fetched_at: datetime | None = Field(description="Of Discogs data: how old it is")

    @classmethod
    def of(cls, side: ReviewSide) -> Self:
        info = side.info
        return cls(
            key=side.key,  # type: ignore[arg-type]
            url=side.url,
            name=info.name if info else None,
            artists=info.artists if info else None,
            year=info.year if info else None,
            fetched_at=info.fetched_at if info else None,
        )


class SideReleaseOut(Read):
    id: int = Field(description="Of the release group")
    title: str
    type: ReleaseKind
    year: int | None
    artists: str


class SideTrackOut(Read):
    number: str
    title: str
    duration_ms: int | None


class MatchSideOut(Sourced):
    """The entry a source record belongs to, which confirming would join with the other one.

    Of an artist or label `sample` has its latest releases; of a release `tracks` are those
    the record's source lists.
    """

    entry_id: int
    name: str
    releases: int = Field(description="Release groups of an artist or label")
    sample: list[SideReleaseOut]
    artists: list[str]
    labels: list[str]
    countries: list[str]
    formats: list[str]
    barcodes: list[str]
    type: ReleaseKind | None
    year: int | None
    editions: int
    tracks: list[SideTrackOut]


class SuggestionOut(BaseModel):
    kind: CatalogKind
    method: MatchMethod
    confidence: float
    first: SideOut
    second: SideOut


class SuggestionPage(BaseModel):
    total: int = Field(description="Undecided suggestions of the kind asked for")
    items: list[SuggestionOut]
    next_cursor: str | None

    @classmethod
    def of(cls, report: ReviewReport) -> Self:
        return cls(
            total=report.total,
            next_cursor=report.next_cursor,
            items=[
                SuggestionOut(
                    kind=item.pair.kind,
                    method=item.pair.method,
                    confidence=item.pair.confidence,
                    first=SideOut.of(item.first),
                    second=SideOut.of(item.second),
                )
                for item in report.items
            ],
        )


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: CatalogKind
    first: SourceKeyText = Field(description="source:key")
    second: SourceKeyText = Field(description="source:key")
    decision: Decision = Field(description="confirm: the same; reject: different")


class DecisionResult(BaseModel):
    kind: CatalogKind
    first: str
    second: str
    decision: Decision | None = Field(description="Null when one was removed")
    change: DecisionChange
    build: BuildOut = Field(
        description="The catalog changes with the next build: `due` says one is needed"
    )

    @classmethod
    def of(cls, report: DecisionReport, build: BuildOverview) -> Self:
        return cls.model_validate(report.as_dict() | {"build": BuildOut.of(build)})


class DecidedOut(BaseModel):
    kind: CatalogKind
    first: SideOut
    second: SideOut
    decision: Decision
    decided_at: datetime
    applied: bool = Field(description="A build has run since")


class DecidedList(BaseModel):
    items: list[DecidedOut]
    next_cursor: str | None

    @classmethod
    def of(cls, page: DecidedPage) -> Self:
        return cls(
            next_cursor=page.next_cursor,
            items=[
                DecidedOut(
                    kind=item.kind,
                    first=SideOut.of(item.first),
                    second=SideOut.of(item.second),
                    decision=item.decision,
                    decided_at=item.decided_at,
                    applied=item.applied,
                )
                for item in page.items
            ],
        )
