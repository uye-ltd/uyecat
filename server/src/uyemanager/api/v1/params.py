"""Query and path parameters the collection routes share."""

from typing import Annotated

from fastapi import Depends, Path, Query

from uyemanager.domain.curation import (
    MAX_TAG_LENGTH,
    OwnFilter,
)

# PostgreSQL takes no NUL character in a text.
_TEXT = r"^[^\x00]*$"

type Limit = Annotated[int, Query(ge=1, le=200)]
type Cursor = Annotated[
    str | None,
    Query(max_length=2000, description="`next_cursor` of the page before, with the same order"),
]
type Words = Annotated[
    str | None,
    Query(
        min_length=1,
        max_length=200,
        pattern=_TEXT,
        description="Every word must be the beginning of a word of the name or title",
    ),
]
type EntryId = Annotated[int, Path(ge=1, le=2**62)]
type EntryIdQuery = Annotated[int | None, Query(ge=1, le=2**62)]
type SpotifyId = Annotated[str, Path(max_length=100, pattern=_TEXT)]
type Year = Annotated[int | None, Query(ge=0, le=9999)]


def _own(
    tag: Annotated[
        str | None,
        Query(min_length=1, max_length=MAX_TAG_LENGTH, pattern=_TEXT, description="Has this tag"),
    ] = None,
    favourite: bool | None = None,
    hidden: Annotated[
        bool, Query(description="Hidden entries are left out; true gives them alone")
    ] = False,
) -> OwnFilter:
    return OwnFilter(tag, favourite, hidden)


type Own = Annotated[OwnFilter, Depends(_own)]
