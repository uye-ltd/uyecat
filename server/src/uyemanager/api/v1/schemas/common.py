from enum import StrEnum

from pydantic import BaseModel

from uyecat.domain.models import (
    TaskSource,
)


class SourceName(StrEnum):
    spotify = "spotify"
    discogs = "discogs"
    bandcamp = "bandcamp"

    @property
    def task_source(self) -> TaskSource:
        return TaskSource(self.value)

    @classmethod
    def of(cls, source: TaskSource) -> SourceName:
        return cls(source.value)


class Me(BaseModel):
    """Who is signed in."""

    username: str | None
    roles: list[str]
