"""Unit of work for the Bandcamp repository: one session per ``async with`` block."""

from types import TracebackType
from typing import Self

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from spotify_scraper.domain.bandcamp_ports import BandcampRepository
from spotify_scraper.infra.db.bandcamp.repository import SqlAlchemyBandcampRepository


class SqlAlchemyBandcampUnitOfWork:
    """Rolls back anything left uncommitted when the block ends."""

    bandcamp: BandcampRepository

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory
        self._session: AsyncSession | None = None

    async def __aenter__(self) -> Self:
        self._session = self._session_factory()
        self.bandcamp = SqlAlchemyBandcampRepository(self._session)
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
