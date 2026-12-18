from types import TracebackType
from typing import Self
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from spotify_scraper.app.task_scope import TaskScopedCatalogRepository
from spotify_scraper.domain.ports import (
    CatalogQueries,
    CatalogRepository,
    ProvenanceRepository,
    QuotaRepository,
    RawPayloadRepository,
    TaskRepository,
)
from spotify_scraper.infra.db.repository_set import SqlAlchemyRepositories


class SqlAlchemyUnitOfWork:
    """Owns one session per ``async with`` block and rolls back anything left uncommitted.

    Given a ``task_id`` the repository is wrapped so that every entity written inside the
    block is linked to that task.
    """

    catalog: CatalogRepository
    queries: CatalogQueries
    quotas: QuotaRepository
    payloads: RawPayloadRepository
    provenance: ProvenanceRepository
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
        repositories = SqlAlchemyRepositories(self._session)
        self.tasks = repositories.tasks
        self.provenance = repositories.provenance
        self.payloads = repositories.payloads
        self.quotas = repositories.quotas
        self.queries = repositories.queries
        base: CatalogRepository = repositories.catalog
        self.catalog = (
            TaskScopedCatalogRepository(base, self._task_id, repositories.provenance)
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
