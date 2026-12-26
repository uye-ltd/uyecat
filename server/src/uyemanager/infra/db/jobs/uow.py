"""Unit of work for the job queue: one session per ``async with`` block."""

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from uyecat.domain.ports import (
    TaskRepository,
)
from uyemanager.infra.db.curation.subjects import (
    SqlHiddenSubjects,
)
from uyemanager.infra.db.jobs.outbox import (
    SqlAlchemyNoticeRepository,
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
    NoticeRepository,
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
    notices: NoticeRepository
    tasks: TaskRepository

    def __init__(
        self, session_factory: async_sessionmaker[AsyncSession], *, notify: bool = False
    ) -> None:
        """With *notify* messages are put into the outbox."""
        super().__init__(session_factory)
        self._notify = notify

    def _open(self, session: AsyncSession) -> None:
        self.jobs = SqlAlchemyJobRepository(session)
        self.settings = SqlAlchemySettingsRepository(session)
        self.usage = SqlAlchemyUsageRepository(session)
        self.builds = SqlAlchemyBuildRepository(session)
        self.reparse = SqlAlchemyReparseRepository(session)
        self.hidden = SqlHiddenSubjects(session)
        self.notices = SqlAlchemyNoticeRepository(session, enabled=self._notify)
        self.tasks = SqlAlchemyTaskRepository(session)
