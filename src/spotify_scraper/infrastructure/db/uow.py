from types import TracebackType
from typing import Self
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from spotify_scraper.application.task_scope import TaskScopedCatalogRepository
from spotify_scraper.domain.ports import CatalogRepository
from spotify_scraper.infrastructure.db.repositories import SqlAlchemyCatalogRepository


class SqlAlchemyUnitOfWork:
    """Owns one session per ``async with`` block and rolls back anything left uncommitted.

    Given a ``task_id`` the repository is wrapped so that every entity written inside the
    block is linked to that task.
    """

    catalog: CatalogRepository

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
        base: CatalogRepository = SqlAlchemyCatalogRepository(self._session)
        self.catalog = (
            TaskScopedCatalogRepository(base, self._task_id) if self._task_id is not None else base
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
