"""Unit of work for the user's own data: one session per ``async with`` block."""

from sqlalchemy.ext.asyncio import AsyncSession

from uyemanager.domain.curation_ports import (
    CurationRepository,
)
from uyemanager.infra.db.curation.repository import (
    SqlCurationRepository,
)
from uyemanager.infra.db.uow_base import (
    SqlUnitOfWorkBase,
)


class SqlAlchemyCurationUnitOfWork(SqlUnitOfWorkBase):
    curation: CurationRepository

    def _open(self, session: AsyncSession) -> None:
        self.curation = SqlCurationRepository(session)
