"""Unit of work for the catalog: one session per ``async with`` block."""

from sqlalchemy.ext.asyncio import AsyncSession

from uyecat.domain.catalog_ports import CatalogStore, DecisionRepository, TrackStore
from uyecat.domain.ports import TaskRepository
from uyecat.infra.db.catalog.decisions import SqlAlchemyDecisionRepository
from uyecat.infra.db.catalog.repository import SqlAlchemyCatalogStore
from uyecat.infra.db.catalog.tracks import SqlAlchemyTrackStore
from uyecat.infra.db.tasks_repository import SqlAlchemyTaskRepository
from uyecat.infra.db.uow_base import SqlUnitOfWorkBase


class SqlAlchemyCatalogUnitOfWork(SqlUnitOfWorkBase):
    """Rolls back anything left uncommitted when the block ends."""

    catalog: CatalogStore
    tracks: TrackStore
    decisions: DecisionRepository
    tasks: TaskRepository

    def _open(self, session: AsyncSession) -> None:
        self.catalog = SqlAlchemyCatalogStore(session)
        self.tracks = SqlAlchemyTrackStore(session)
        self.decisions = SqlAlchemyDecisionRepository(session)
        self.tasks = SqlAlchemyTaskRepository(session)
