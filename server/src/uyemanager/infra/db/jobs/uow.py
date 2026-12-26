"""Unit of work for the job queue: one session per ``async with`` block."""

from sqlalchemy.ext.asyncio import AsyncSession

from uyecat.domain.ports import (
    TaskRepository,
)
from uyemanager.infra.db.curation.subjects import (
    SqlHiddenSubjects,
)
from uyemanager.infra.db.jobs.repository import (
    SqlAlchemyBuildRepository,
    SqlAlchemyJobRepository,
    SqlAlchemyReparseRepository,
    SqlAlchemySettingsRepository,
    SqlAlchemyUsageRepository,
)
from uyemanager.infra.db.tasks_repository import (
    SqlAlchemyTaskRepository,
)
from uyemanager.infra.db.uow_base import (
    SqlUnitOfWorkBase,
)
from uyemanager.jobs.ports import (
    BuildRepository,
    HiddenRepository,
    JobRepository,
    ReparseRepository,
    SettingsRepository,
    UsageRepository,
)


class SqlAlchemyJobUnitOfWork(SqlUnitOfWorkBase):
    """Rolls back anything left uncommitted when the block ends."""

    jobs: JobRepository
    settings: SettingsRepository
    usage: UsageRepository
    builds: BuildRepository
    reparse: ReparseRepository
    hidden: HiddenRepository
    tasks: TaskRepository

    def _open(self, session: AsyncSession) -> None:
        self.jobs = SqlAlchemyJobRepository(session)
        self.settings = SqlAlchemySettingsRepository(session)
        self.usage = SqlAlchemyUsageRepository(session)
        self.builds = SqlAlchemyBuildRepository(session)
        self.reparse = SqlAlchemyReparseRepository(session)
        self.hidden = SqlHiddenSubjects(session)
        self.tasks = SqlAlchemyTaskRepository(session)
