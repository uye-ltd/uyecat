"""Unit of work for the Bandcamp repository: one session per ``async with`` block."""

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from uyecat.domain.bandcamp_ports import (
    BandcampRepository,
)
from uyecat.domain.ports import (
    SourceProvenance,
    TaskRepository,
)
from uyemanager.app.source_task_scope import (
    TaskScopedBandcampRepository,
)
from uyemanager.infra.db.bandcamp.models import (
    BandcampTaskEntityRow,
)
from uyemanager.infra.db.bandcamp.repository import (
    SqlAlchemyBandcampRepository,
)
from uyemanager.infra.db.source_provenance import (
    SqlSourceProvenance,
)
from uyemanager.infra.db.tasks_repository import (
    SqlAlchemyTaskRepository,
)
from uyemanager.infra.db.uow_base import (
    SqlUnitOfWorkBase,
)


class SqlAlchemyBandcampUnitOfWork(SqlUnitOfWorkBase):
    """Rolls back anything left uncommitted when the block ends.

    Given a ``task_id`` the repository links every entity written inside the block to that task.
    """

    bandcamp: BandcampRepository
    provenance: SourceProvenance
    tasks: TaskRepository

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        task_id: UUID | None = None,
    ) -> None:
        super().__init__(session_factory)
        self._task_id = task_id

    def _open(self, session: AsyncSession) -> None:
        self.tasks = SqlAlchemyTaskRepository(session)
        self.provenance = SqlSourceProvenance(session, BandcampTaskEntityRow)
        base: BandcampRepository = SqlAlchemyBandcampRepository(session)
        self.bandcamp = (
            TaskScopedBandcampRepository(base, self._task_id, self.provenance)
            if self._task_id is not None
            else base
        )
