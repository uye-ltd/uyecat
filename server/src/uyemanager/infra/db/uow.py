from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from uyecat.domain.ports import (
    CatalogQueries,
    CatalogRepository,
    ProvenanceRepository,
    QuotaRepository,
    RawPayloadRepository,
    TaskRepository,
)
from uyemanager.app.task_scope import (
    TaskScopedCatalogRepository,
)
from uyemanager.infra.db.repository_set import (
    SqlAlchemyRepositories,
)
from uyemanager.infra.db.uow_base import (
    SqlUnitOfWorkBase,
)


class SqlAlchemyUnitOfWork(SqlUnitOfWorkBase):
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
        super().__init__(session_factory)
        self._task_id = task_id

    def _open(self, session: AsyncSession) -> None:
        repositories = SqlAlchemyRepositories(session)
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
