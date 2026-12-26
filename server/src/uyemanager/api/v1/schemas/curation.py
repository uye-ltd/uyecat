"""The user's own data about entries."""

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from uyemanager.domain.curation import (
    MAX_NOTE_LENGTH,
    MAX_TAG_LENGTH,
    OwnChange,
)

# Postgres text cannot hold NUL.
_NO_NUL = r"^[^\x00]*$"
TagText = Annotated[
    str, StringConstraints(min_length=1, max_length=MAX_TAG_LENGTH, pattern=_NO_NUL)
]


class Read(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class OwnOut(Read):
    """What the user says of an entry. An entry has what any of its source records has."""

    favourite: bool
    hidden: bool = Field(description="Left out of lists and search, and scans pass over it")
    tags: list[str]
    note: str = Field(description="Two notes of entries that became one are both here")
    noted_at: datetime | None


class OwnIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    favourite: bool | None = None
    hidden: bool | None = None
    note: Annotated[str, StringConstraints(max_length=MAX_NOTE_LENGTH, pattern=_NO_NUL)] | None = (
        None
    )

    def to_change(self) -> OwnChange:
        note = None if self.note is None else self.note.strip()
        return OwnChange(self.favourite, self.hidden, note)


class TagIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tag: TagText


class KindCountsOut(Read):
    artists: int
    labels: int
    releases: int
    tracks: int


class TagCountOut(Read):
    tag: str
    counts: KindCountsOut


class SummaryOut(Read):
    """Counts of catalog entries."""

    tags: list[TagCountOut]
    favourites: KindCountsOut
    hidden: KindCountsOut
