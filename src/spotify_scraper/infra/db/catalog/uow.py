"""Unit of work for the catalog: one session per ``async with`` block."""

from types import TracebackType
from typing import Self

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from spotify_scraper.domain.catalog_ports import CatalogStore, DecisionRepository
from spotify_scraper.domain.ports import TaskRepository
from spotify_scraper.infra.db.catalog.decisions import SqlAlchemyDecisionRepository
from spotify_scraper.infra.db.catalog.repository import SqlAlchemyCatalogStore
from spotify_scraper.infra.db.tasks_repository import SqlAlchemyTaskRepository


class SqlAlchemyCatalogUnitOfWork:
    """Rolls back anything left uncommitted when the block ends."""

    catalog: CatalogStore
    decisions: DecisionRepository
    tasks: TaskRepository

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory
        self._session: AsyncSession | None = None

    async def __aenter__(self) -> Self:
        self._session = self._session_factory()
        self.catalog = SqlAlchemyCatalogStore(self._session)
        self.decisions = SqlAlchemyDecisionRepository(self._session)
        self.tasks = SqlAlchemyTaskRepository(self._session)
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
