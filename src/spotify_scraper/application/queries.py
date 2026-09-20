"""Read-only use cases: catalog search and local database inspection."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from spotify_scraper.domain.errors import ArtistNotFoundError, ScraperError
from spotify_scraper.domain.models import (
    Artist,
    EntityType,
    LibraryStatus,
    ReleaseSummary,
    ScrapeTask,
    SourceId,
    TaskSummary,
)
from spotify_scraper.domain.ports import CatalogGateway, UnitOfWork, UnitOfWorkFactory
from spotify_scraper.infrastructure.spotify.refs import parse_artist_ref


class TaskNotFoundError(ScraperError):
    """No task with the requested id is stored locally."""


@dataclass(frozen=True, slots=True)
class ArtistView:
    artist: Artist
    releases: list[ReleaseSummary]
    tasks: list[ScrapeTask]


@dataclass(frozen=True, slots=True)
class TaskTree:
    """Read model: recent tasks, each with the subtasks it spawned."""

    roots: list[tuple[ScrapeTask, list[ScrapeTask]]]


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

    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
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
                releases=await uow.catalog.artist_releases(artist.id),
                tasks=await uow.catalog.tasks_for_entity(EntityType.artist, artist.source_id),
            )

    async def _lookup(self, uow: UnitOfWork, reference: str) -> Artist | None:
        parsed = parse_artist_ref(reference)
        if parsed.artist_id:
            return await uow.catalog.get_artist(SourceId(value=parsed.artist_id))
        matches = await uow.catalog.find_artists_by_name(parsed.query or "", limit=1)
        return matches[0] if matches else None


class StatsUseCase:
    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(self, recent_tasks: int = 5) -> StatsView:
        async with self._uow_factory() as uow:
            return StatsView(
                counts=await uow.catalog.table_counts(),
                recent_tasks=await uow.catalog.recent_tasks(recent_tasks),
            )


class ListTasksUseCase:
    """Recent top-level tasks, each with its children."""

    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(self, limit: int = 20) -> TaskTree:
        async with self._uow_factory() as uow:
            recent = await uow.catalog.recent_tasks(limit)
            roots = [task for task in recent if task.parent_id is None]
            return TaskTree(
                roots=[(task, await uow.catalog.child_tasks(task.id)) for task in roots]
            )


class ShowTaskUseCase:
    """Reports one task and how many entities of each type it is linked to."""

    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(self, task_id: UUID) -> TaskSummary:
        async with self._uow_factory() as uow:
            task = await uow.catalog.get_task(task_id)
            if task is None:
                raise TaskNotFoundError(f"no task with id {task_id}")
            return TaskSummary(
                task=task,
                entity_counts=await uow.catalog.task_entity_counts(task_id),
                children=await uow.catalog.child_tasks(task_id),
            )


# A rough per-artist cost: the artist, a page of releases, and the batched album and
# track reads behind them. Only ever shown as an order of magnitude.
REQUESTS_PER_ARTIST = 3


class LibraryStatusUseCase:
    """How much of the library is stored, and what a sweep would still owe.

    Reads only the database, so it answers with an exhausted quota and needs no scopes.
    """

    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(self, stale_after: timedelta) -> LibraryStatus:
        async with self._uow_factory() as uow:
            return await uow.catalog.library_status(datetime.now(UTC) - stale_after)
