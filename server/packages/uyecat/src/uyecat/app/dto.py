from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from uyecat.app.stop import (
    StopReason,
)
from uyecat.domain.models import (
    AlbumGroup,
    AlbumProfile,
    Artist,
    CatalogProfile,
    TaskStatus,
)


@dataclass(frozen=True, slots=True)
class ScrapeRequest:
    reference: str
    market: str | None = None
    include_groups: tuple[AlbumGroup, ...] = (AlbumGroup.album, AlbumGroup.single)
    fetch_tracks: bool = True
    fetch_full_tracks: bool = True
    store_raw_payloads: bool = True
    dry_run: bool = False

    @property
    def profile(self) -> CatalogProfile:
        return CatalogProfile(
            self.market, self.include_groups, self.fetch_tracks, self.fetch_full_tracks
        )

    @property
    def album_profile(self) -> AlbumProfile:
        return AlbumProfile(self.market, self.fetch_tracks, self.fetch_full_tracks)


@dataclass(frozen=True, slots=True)
class ScrapeReport:
    task_id: UUID
    artist: Artist
    status: TaskStatus
    started_at: datetime
    finished_at: datetime | None = None
    counters: dict[str, int] = field(default_factory=dict)
    attempt_counters: dict[str, int] = field(default_factory=dict)
    stop_reason: StopReason | None = None
    error: str | None = None
    # Of a failed run: trying again later may help, as `ScraperError.transient` says.
    transient: bool = False
    dry_run: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "task_id": str(self.task_id),
            "artist": {
                "id": self.artist.source_id.value,
                "source": self.artist.source_id.source.value,
                "name": self.artist.name,
            },
            "status": self.status.value,
            "started_at": self.started_at.isoformat(),
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "counters": self.counters,
            "attempt_counters": self.attempt_counters,
            "stop_reason": self.stop_reason.value if self.stop_reason else None,
            "error": self.error,
            "dry_run": self.dry_run,
        }
