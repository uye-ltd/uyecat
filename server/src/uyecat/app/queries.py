"""Read-only use cases: catalog search and local database inspection."""

import math
from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

from uyecat.app.albums import DEFAULT_ALBUM_BATCH
from uyecat.domain.errors import ArtistNotFoundError, ScraperError
from uyecat.domain.models import (
    Artist,
    ArtistReference,
    CatalogShape,
    EntityType,
    ReleaseSummary,
    ScrapeTask,
    SourceId,
    TaskListFilter,
    TaskSummary,
)
from uyecat.domain.ports import CatalogGateway, UnitOfWork, UnitOfWorkFactory


class TaskNotFoundError(ScraperError):
    """No task with the requested id is stored locally."""


@dataclass(frozen=True, slots=True)
class ArtistView:
    artist: Artist
    releases: list[ReleaseSummary]
    tasks: list[ScrapeTask]


@dataclass(frozen=True, slots=True)
class TaskPage:
    tasks: list[ScrapeTask]
    total: int
    limit: int
    offset: int


@dataclass(frozen=True, slots=True)
class StatsView:
    counts: dict[str, int]
    recent_tasks: list[ScrapeTask]


class SearchArtistsUseCase:
    def __init__(self, gateway: CatalogGateway) -> None:
        self._gateway = gateway

    async def execute(self, query: str, limit: int) -> list[Artist]:
        return await self._gateway.search_artists(query, limit)


class ShowArtistUseCase:
    """Renders what the local database holds for an artist, without touching the API."""

    def __init__(
        self, uow_factory: UnitOfWorkFactory, parse_reference: Callable[[str], ArtistReference]
    ) -> None:
        self._parse_reference = parse_reference
        self._uow_factory = uow_factory

    async def execute(self, reference: str) -> ArtistView:
        async with self._uow_factory() as uow:
            artist = await self._lookup(uow, reference)
            if artist is None:
                raise ArtistNotFoundError(f"{reference!r} is not in the local database")
            if artist.id is None:  # pragma: no cover - a stored artist always has one
                raise ScraperError(f"stored artist {artist.source_id.value} has no internal id")
            return ArtistView(
                artist=artist,
                releases=await uow.queries.artist_releases(artist.id, artist.source_id.source),
                tasks=await uow.provenance.tasks_for_entity(EntityType.artist, artist.source_id),
            )

    async def _lookup(self, uow: UnitOfWork, reference: str) -> Artist | None:
        parsed = self._parse_reference(reference)
        if parsed.artist_id:
            return await uow.queries.get_artist(SourceId(value=parsed.artist_id))
        matches = await uow.queries.find_artists_by_name(parsed.query or "", limit=1)
        return matches[0] if matches else None


class StatsUseCase:
    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(self, recent_tasks: int = 5) -> StatsView:
        async with self._uow_factory() as uow:
            return StatsView(
                counts=await uow.queries.table_counts(),
                recent_tasks=await uow.tasks.recent_tasks(recent_tasks),
            )


class ListTasksUseCase:
    """Filtered task history, newest first."""

    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(
        self, filters: TaskListFilter, *, limit: int = 20, offset: int = 0
    ) -> TaskPage:
        async with self._uow_factory() as uow:
            tasks, total = await uow.tasks.list_tasks(filters, limit=limit, offset=offset)
            return TaskPage(tasks=tasks, total=total, limit=limit, offset=offset)


class ShowTaskUseCase:
    """Reports one task and how many entities of each type it is linked to."""

    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(self, task_id: UUID) -> TaskSummary:
        async with self._uow_factory() as uow:
            task = await uow.tasks.get_task(task_id)
            if task is None:
                raise TaskNotFoundError(f"no task with id {task_id}")
            return TaskSummary(
                task=task,
                entity_counts=await uow.provenance.task_entity_counts(task_id, task.source),
                children=await uow.tasks.child_tasks(task_id),
            )


# What one album costs once its ids are known: a twentieth of a batched `/albums` read, plus
# a quarter of a `/tracks` read of 50 ids when full tracks are asked for, at about 12 tracks
# an album. See `docs/spotify_api.md`.
REQUESTS_PER_ALBUM = 0.05
REQUESTS_PER_ALBUM_TRACKS = 0.25
TRACKS_PER_ALBUM = 12


@dataclass(frozen=True, slots=True)
class ReadRates:
    """How much one request brings back, as the settings have it."""

    album_page_size: int = 50
    # Whether albums and tracks are read in batches, or one to a request.
    batched: bool = True


DEFAULT_READ_RATES = ReadRates()


def estimate_label_requests(
    candidates: int, rates: ReadRates, *, search_requests: int, full_tracks: bool
) -> int:
    """Price a label scrape: the searches it walked, then every candidate read as an album."""
    rate = REQUESTS_PER_ALBUM if rates.batched else 1
    if full_tracks:
        rate += REQUESTS_PER_ALBUM_TRACKS if rates.batched else TRACKS_PER_ALBUM
    # Rounded first, or float noise on an exact product would add a request.
    return search_requests + math.ceil(round(candidates * rate, 6))


def requests_per_artist(
    shape: CatalogShape, rates: ReadRates, *, full_tracks: bool
) -> float | None:
    """Price one average artist: itself, the listings of its releases, and each release."""
    albums = shape.albums_per_artist
    if albums is None:
        return None
    cost = 1 + shape.listing_requests / shape.walked_artists
    cost += math.ceil(albums / DEFAULT_ALBUM_BATCH) if rates.batched else albums
    if full_tracks:
        cost += albums * (REQUESTS_PER_ALBUM_TRACKS if rates.batched else TRACKS_PER_ALBUM)
    return cost


@dataclass(frozen=True, slots=True)
class CostEstimate:
    """What a deep pass over *artists* would spend, going by the artists walked already.

    ``None`` until at least one artist has been walked in the groups asked for. A made-up
    constant was worse than no answer: it made a run that takes weeks of quota look trivial.
    """

    artists: int
    albums_per_artist: float | None
    requests_per_artist: float | None

    @property
    def albums(self) -> int | None:
        if self.albums_per_artist is None:
            return None
        return round(self.artists * self.albums_per_artist)

    @property
    def requests(self) -> int | None:
        if self.requests_per_artist is None:
            return None
        return round(self.artists * self.requests_per_artist)
