"""SQL adapter for the task journal shared by every source."""

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.sql.elements import ColumnElement

from uyecat.domain.models import (
    ScrapeTask,
    TaskListFilter,
)
from uyemanager.infra.db import (
    mappers,
)
from uyemanager.infra.db.models import (
    TaskRow,
)
from uyemanager.infra.db.repository_base import (
    SqlWriteBase,
)


class SqlAlchemyTaskRepository(SqlWriteBase):
    async def save_task(self, task: ScrapeTask) -> None:
        await self._upsert(TaskRow, [mappers.task_row(task)])

    async def recent_tasks(self, limit: int) -> list[ScrapeTask]:
        stmt = select(TaskRow).order_by(TaskRow.started_at.desc()).limit(limit)
        rows = (await self._session.execute(stmt)).scalars().all()
        return [mappers.to_task(row) for row in rows]

    async def list_tasks(
        self, filters: TaskListFilter, *, limit: int, offset: int
    ) -> tuple[list[ScrapeTask], int]:
        predicates: list[ColumnElement[bool]] = []
        if filters.sources:
            predicates.append(TaskRow.source.in_(filters.sources))
        if filters.statuses:
            predicates.append(TaskRow.status.in_(filters.statuses))
        if filters.kinds:
            predicates.append(TaskRow.kind.in_(filters.kinds))
        if filters.target:
            predicates.append(TaskRow.target.icontains(filters.target, autoescape=True))
        if filters.since:
            predicates.append(TaskRow.started_at >= filters.since)
        if filters.until:
            predicates.append(TaskRow.started_at <= filters.until)
        stmt = select(TaskRow).where(*predicates).order_by(TaskRow.started_at.desc())
        count_stmt = select(func.count()).select_from(TaskRow).where(*predicates)
        rows = (await self._session.execute(stmt.limit(limit).offset(offset))).scalars().all()
        total = (await self._session.execute(count_stmt)).scalar_one()
        return [mappers.to_task(row) for row in rows], total

    async def child_tasks(self, task_id: UUID) -> list[ScrapeTask]:
        stmt = select(TaskRow).where(TaskRow.parent_id == task_id).order_by(TaskRow.started_at)
        rows = (await self._session.execute(stmt)).scalars().all()
        return [mappers.to_task(row) for row in rows]

    async def get_task(self, task_id: UUID) -> ScrapeTask | None:
        row = await self._session.get(TaskRow, task_id)
        return mappers.to_task(row) if row is not None else None
