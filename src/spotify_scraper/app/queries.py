"""Read-only use cases: catalog search and local database inspection."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from spotify_scraper.app.quota import QuotaView
from spotify_scraper.domain.errors import ArtistNotFoundError, ScraperError
from spotify_scraper.domain.models import (
    Artist,
    ArtistReference,
    EntityType,
    LibraryStatus,
    ReleaseSummary,
    ScrapeTask,
    SourceId,
    TaskListFilter,
    TaskSummary,
)
from spotify_scraper.domain.ports import CatalogGateway, UnitOfWork, UnitOfWorkFactory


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


# What one album costs once its ids are known: a twentieth of a batched `/albums` read,
# plus one track page when full tracks are asked for. Measured, not guessed — see
# `docs/spotify_api.md`.
REQUESTS_PER_ALBUM = 0.05
REQUESTS_PER_ALBUM_WITH_TRACKS = 1.05


@dataclass(frozen=True, slots=True)
class CostEstimate:
    """What a deep pass over *artists* would spend, from what walks already cost.

    ``None`` until at least one artist has been walked. A made-up constant was worse than
    no answer: the old one said 3 requests per artist where the real figure is near 600,
    so a run that looked trivial was in fact weeks of quota.
    """

    artists: int
    albums_per_artist: float | None
    requests_per_album: float

    @property
    def albums(self) -> int | None:
        if self.albums_per_artist is None:
            return None
        return round(self.artists * self.albums_per_artist)

    @property
    def requests(self) -> int | None:
        albums = self.albums
        return None if albums is None else round(albums * self.requests_per_album)


@dataclass(frozen=True, slots=True)
class LibraryView:
    """What is stored, what is owed, and what the allowance currently forbids."""

    status: LibraryStatus
    quota: QuotaView
    cost: CostEstimate


class LibraryStatusUseCase:
    """How much of the library is stored, and what a sweep would still owe.

    Reads only the database, so it answers with an exhausted quota and needs no scopes —
    which is the point, since answering "when can I run again" must not need a request.
    """

    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(self, stale_after: timedelta) -> LibraryView:
        now = datetime.now(UTC)
        async with self._uow_factory() as uow:
            status = await uow.queries.library_status(now - stale_after)
            shape = await uow.queries.catalog_shape()
            return LibraryView(
                status=status,
                quota=QuotaView(limits=tuple(await uow.quotas.rate_limits()), now=now),
                cost=CostEstimate(
                    artists=status.deepen_remaining,
                    albums_per_artist=shape.albums_per_artist,
                    requests_per_album=REQUESTS_PER_ALBUM_WITH_TRACKS,
                ),
            )
