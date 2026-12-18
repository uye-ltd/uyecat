"""Unit of work for the Discogs repository: one session per ``async with`` block."""

from types import TracebackType
from typing import Self
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from spotify_scraper.app.source_task_scope import TaskScopedDiscogsRepository
from spotify_scraper.domain.discogs_ports import DiscogsRepository
from spotify_scraper.domain.ports import SourceProvenance, TaskRepository
from spotify_scraper.infra.db.discogs.models import DiscogsTaskEntityRow
from spotify_scraper.infra.db.discogs.repository import SqlAlchemyDiscogsRepository
from spotify_scraper.infra.db.source_provenance import SqlSourceProvenance
from spotify_scraper.infra.db.tasks_repository import SqlAlchemyTaskRepository


class SqlAlchemyDiscogsUnitOfWork:
    """Rolls back anything left uncommitted when the block ends.

    Given a ``task_id`` the repository links every entity written inside the block to that task.
    """

    discogs: DiscogsRepository
    provenance: SourceProvenance
    tasks: TaskRepository

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        task_id: UUID | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._task_id = task_id
        self._session: AsyncSession | None = None

    async def __aenter__(self) -> Self:
        self._session = self._session_factory()
        self.tasks = SqlAlchemyTaskRepository(self._session)
        self.provenance = SqlSourceProvenance(self._session, DiscogsTaskEntityRow)
        base: DiscogsRepository = SqlAlchemyDiscogsRepository(self._session)
        self.discogs = (
            TaskScopedDiscogsRepository(base, self._task_id, self.provenance)
            if self._task_id is not None
            else base
        )
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if self._session is None:
            return
        try:
            await self._session.rollback()
        finally:
            await self._session.close()
            self._session = None

    async def commit(self) -> None:
        if self._session is not None:
            await self._session.commit()

    async def rollback(self) -> None:
        if self._session is not None:
            await self._session.rollback()
