from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import asdict, fields
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, Select, and_, delete, exists, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased

from uyecat.domain.bandcamp import (
    BandcampEntityType,
)
from uyecat.domain.discogs import (
    DiscogsEntityType,
)
from uyecat.domain.models import (
    EntityType,
    TaskSource,
)
from uyemanager.infra.db.bandcamp.models import (
    BandcampTaskEntityRow,
)
from uyemanager.infra.db.discogs.models import (
    DiscogsTaskEntityRow,
)
from uyemanager.infra.db.jobs import (
    mappers,
)
from uyemanager.infra.db.jobs.models import (
    CatalogBuildRow,
    JobEventRow,
    JobRow,
    JobStepRow,
    ReparseRow,
    RequestUsageRow,
    SettingRow,
)
from uyemanager.infra.db.models import (
    TaskEntityRow,
    TaskRow,
)
from uyemanager.infra.db.repository_base import (
    SqlWriteBase,
)
from uyemanager.jobs.builds import (
    BuildRecord,
)
from uyemanager.jobs.models import (
    Job,
    JobEvent,
    JobState,
    JobStep,
    LeaseLostError,
    SourceBusyError,
    StopRequest,
    WaitReason,
)
from uyemanager.jobs.reparse import (
    ReparseRecord,
)

_THE_BUILD = 1
_OVER = [state.value for state in JobState if state.over]


def _runnable(now: datetime) -> ColumnElement[bool]:
    """Of a step: it waits for nothing, and those before it are over."""
    earlier = aliased(JobStepRow)
    return and_(
        or_(
            JobStepRow.state == JobState.queued,
            and_(JobStepRow.state == JobState.waiting, JobStepRow.not_before <= now),
        ),
        ~exists().where(
            earlier.job_id == JobStepRow.job_id,
            earlier.source == JobStepRow.source,
            earlier.sequence < JobStepRow.sequence,
            earlier.state.not_in(_OVER),
        ),
    )


class SqlAlchemyJobRepository(SqlWriteBase):
    async def add(self, job: Job) -> Job:
        await self._session.execute(pg_insert(JobRow).values(mappers.job_row(job)))
        await self._session.execute(
            pg_insert(JobStepRow).values([mappers.step_row(step) for step in job.steps])
        )
        stored = await self.get(job.id)
        assert stored is not None
        return stored

    async def get(self, job_id: UUID, *, lock: bool = False) -> Job | None:
        jobs = await self._jobs(select(JobRow).where(JobRow.id == job_id), lock=lock)
        return jobs[0] if jobs else None

    async def save(self, job: Job) -> None:
        await self._session.execute(
            update(JobRow).where(JobRow.id == job.id).values(mappers.job_row(job))
        )
        for step in job.steps:
            await self.save_step(step)

    async def unfinished(self, *, lock: bool = False) -> list[Job]:
        jobs = await self._jobs(select(JobRow).where(JobRow.finished_at.is_(None)), lock=lock)
        return sorted(jobs, key=lambda job: job.queue_key)

    async def finished(self, *, limit: int, offset: int) -> tuple[list[Job], int]:
        over = JobRow.finished_at.is_not(None)
        page = (
            select(JobRow)
            .where(over)
            .order_by(JobRow.finished_at.desc(), JobRow.id)
            .limit(limit)
            .offset(offset)
        )
        total = await self._session.scalar(select(func.count()).select_from(JobRow).where(over))
        return await self._jobs(page), total or 0

    async def failed(self, since: datetime, *, limit: int) -> list[Job]:
        def with_step(state: JobState) -> ColumnElement[bool]:
            return exists().where(JobStepRow.job_id == JobRow.id, JobStepRow.state == state)

        stmt = (
            select(JobRow)
            .where(
                JobRow.finished_at >= since,
                with_step(JobState.failed),
                ~with_step(JobState.cancelled),
            )
            .order_by(JobRow.finished_at.desc(), JobRow.id)
            .limit(limit)
        )
        return await self._jobs(stmt)

    async def repeated(self) -> list[Job]:
        stmt = select(JobRow).where(JobRow.repeat_every.is_not(None))
        return await self._jobs(stmt.order_by(JobRow.next_run_at.nulls_first(), JobRow.id))

    async def last_of_series(self, series: UUID) -> UUID | None:
        stmt = select(JobRow.id).where(
            or_(JobRow.id == series, JobRow.repeat_of == series), JobRow.repeat_every.is_not(None)
        )
        return await self._session.scalar(stmt)

    async def place(self, positions: Mapping[UUID, int]) -> None:
        for job_id in sorted(positions):
            await self._session.execute(
                update(JobRow).where(JobRow.id == job_id).values(position=positions[job_id])
            )

    async def lock_due_repeat(self, now: datetime) -> Job | None:
        stmt = (
            select(JobRow.id)
            .where(JobRow.next_run_at <= now)
            .order_by(JobRow.next_run_at, JobRow.id)
            .limit(1)
            .with_for_update(skip_locked=True, key_share=True)
        )
        job_id = await self._session.scalar(stmt)
        return await self.get(job_id, lock=True) if job_id else None

    async def lock_next_step(self, source: TaskSource, now: datetime) -> JobStep | None:
        running = aliased(JobStepRow)
        stmt = (
            select(JobStepRow)
            .join(JobRow, JobRow.id == JobStepRow.job_id)
            .where(
                JobStepRow.source == source,
                _runnable(now),
                ~exists().where(running.source == source, running.state == JobState.running),
            )
            # As `Job.queue_key` orders the queue.
            .order_by(JobRow.position, JobStepRow.large, JobRow.created_at, JobRow.id)
            .order_by(JobStepRow.sequence)
            .limit(1)
            .with_for_update(of=JobStepRow, skip_locked=True)
            .execution_options(populate_existing=True)
        )
        row = await self._session.scalar(stmt)
        return mappers.to_step(row) if row else None

    async def has_work(self, now: datetime) -> bool:
        work = or_(JobStepRow.state == JobState.running, _runnable(now))
        return bool(await self._session.scalar(select(exists().where(work))))

    async def save_step(self, step: JobStep) -> None:
        stmt = (
            update(JobStepRow)
            .where(JobStepRow.id == step.id)
            .values(mappers.step_row(step))
            .execution_options(synchronize_session=False)
        )
        try:
            await self._session.execute(stmt)
        except IntegrityError as exc:
            if "uq_job_steps_running_source" not in str(exc.orig):
                raise
            raise SourceBusyError(f"another {step.source} step has just started") from exc

    async def touch(
        self, step: JobStep, now: datetime, *, done: int, total: int | None, requests: int
    ) -> StopRequest | None:
        stmt = (
            update(JobStepRow)
            .where(JobStepRow.id == step.id, JobStepRow.lease_owner == step.lease_owner)
            .values(
                heartbeat_at=now,
                done=done,
                total=total,
                requests=JobStepRow.requests + requests,
            )
            .returning(JobStepRow.id, JobStepRow.stop_request)
            .execution_options(synchronize_session=False)
        )
        row = (await self._session.execute(stmt)).one_or_none()
        if row is None:
            raise LeaseLostError("the step was taken back")
        return StopRequest(row.stop_request) if row.stop_request else None

    async def abandoned(self, before: datetime) -> list[JobStep]:
        stmt = select(JobStepRow).where(
            JobStepRow.state == JobState.running, JobStepRow.heartbeat_at < before
        )
        rows = await self._session.scalars(stmt.order_by(JobStepRow.id))
        return [mappers.to_step(row) for row in rows]

    async def release_ceiling(self, now: datetime) -> None:
        held = (
            select(JobStepRow.id)
            .where(
                JobStepRow.wait_reason == WaitReason.daily_ceiling,
                JobStepRow.state.in_([JobState.waiting, JobState.paused]),
            )
            .order_by(JobStepRow.id)
            .with_for_update()
        )
        ids = (await self._session.scalars(held)).all()
        await self._session.execute(
            update(JobStepRow).where(JobStepRow.id.in_(ids)).values(not_before=now)
        )

    async def found_new(self, job_id: UUID, since: datetime) -> bool:
        steps = select(JobStepRow.task_id).where(JobStepRow.job_id == job_id)
        # A step that walks many artists has a task of its own for each.
        tasks = select(TaskRow.id).where(or_(TaskRow.id.in_(steps), TaskRow.parent_id.in_(steps)))

        def brought(row: type[Any], kinds: tuple[str, ...]) -> ColumnElement[bool]:
            seen, earlier = aliased(row), aliased(row)
            return exists().where(
                seen.task_id.in_(tasks),
                seen.entity_type.in_(kinds),
                ~exists().where(
                    earlier.entity_type == seen.entity_type,
                    earlier.entity_id == seen.entity_id,
                    earlier.first_seen_at < since,
                ),
            )

        releases = or_(
            brought(TaskEntityRow, (EntityType.album,)),
            brought(DiscogsTaskEntityRow, (DiscogsEntityType.release,)),
            brought(BandcampTaskEntityRow, (BandcampEntityType.album, BandcampEntityType.track)),
        )
        return bool(await self._session.scalar(select(releases)))

    async def add_events(self, events: Sequence[JobEvent]) -> None:
        if events:
            rows = [mappers.event_row(event) for event in events]
            await self._session.execute(pg_insert(JobEventRow).values(rows))

    async def events(self, job_id: UUID | None, *, after_id: int, limit: int) -> list[JobEvent]:
        stmt = select(JobEventRow).where(JobEventRow.id > after_id)
        if job_id is not None:
            stmt = stmt.where(JobEventRow.job_id == job_id)
        rows = await self._session.scalars(stmt.order_by(JobEventRow.id).limit(limit))
        return [mappers.to_event(row) for row in rows]

    async def _jobs(self, stmt: Select[tuple[JobRow]], *, lock: bool = False) -> list[Job]:
        """Read jobs with their steps, locking first the jobs and then the steps if asked to.

        ``NO KEY UPDATE`` lets others write events meanwhile, which refer to the job.
        """
        if lock:
            stmt = stmt.order_by(JobRow.id).with_for_update(key_share=True)
        fresh = {"populate_existing": True}
        rows = (await self._session.scalars(stmt.execution_options(**fresh))).all()
        steps = (
            select(JobStepRow)
            .where(JobStepRow.job_id.in_([row.id for row in rows]))
            .order_by(JobStepRow.id)
        )
        if lock:
            steps = steps.with_for_update()
        by_job: dict[UUID, list[JobStepRow]] = defaultdict(list)
        for step in await self._session.scalars(steps.execution_options(**fresh)):
            by_job[step.job_id].append(step)
        return [mappers.to_job(row, by_job[row.id]) for row in rows]


class SqlAlchemySettingsRepository(SqlWriteBase):
    async def read(self) -> dict[str, Any]:
        rows = await self._session.scalars(select(SettingRow))
        return {row.key: row.value for row in rows}

    async def write(self, values: Mapping[str, Any]) -> None:
        await self._session.execute(delete(SettingRow).where(SettingRow.key.not_in(list(values))))
        rows = [{"key": key, "value": value} for key, value in values.items()]
        if rows:
            await self._upsert(SettingRow, rows)


class SqlAlchemyBuildRepository(SqlWriteBase):
    async def read(self, *, lock: bool = False) -> BuildRecord:
        """Read the row. To be locked it has to exist, so the first caller makes it."""
        stmt = select(CatalogBuildRow).execution_options(populate_existing=True)
        if lock:
            first = pg_insert(CatalogBuildRow).values(id=_THE_BUILD)
            await self._session.execute(first.on_conflict_do_nothing())
            stmt = stmt.with_for_update()
        row = await self._session.scalar(stmt)
        if row is None:
            return BuildRecord()
        return BuildRecord(
            **{field.name: getattr(row, field.name) for field in fields(BuildRecord)}
        )

    async def save(self, record: BuildRecord) -> None:
        await self._session.execute(
            update(CatalogBuildRow)
            .where(CatalogBuildRow.id == _THE_BUILD)
            .values(asdict(record))
            .execution_options(synchronize_session=False)
        )


class SqlAlchemyReparseRepository(SqlWriteBase):
    async def read(self, *, lock: bool = False) -> ReparseRecord:
        """Read the row. To be locked it has to exist, so the first caller makes it."""
        stmt = select(ReparseRow).execution_options(populate_existing=True)
        if lock:
            first = pg_insert(ReparseRow).values(id=_THE_BUILD)
            await self._session.execute(first.on_conflict_do_nothing())
            stmt = stmt.with_for_update()
        row = await self._session.scalar(stmt)
        if row is None:
            return ReparseRecord()
        return ReparseRecord(
            **{field.name: getattr(row, field.name) for field in fields(ReparseRecord)}
        )

    async def save(self, record: ReparseRecord) -> None:
        await self._session.execute(
            update(ReparseRow)
            .where(ReparseRow.id == _THE_BUILD)
            .values(asdict(record))
            .execution_options(synchronize_session=False)
        )


class SqlAlchemyUsageRepository(SqlWriteBase):
    async def add(self, source: TaskSource, hour: datetime, *, large: bool, requests: int) -> None:
        stmt = pg_insert(RequestUsageRow).values(mappers.usage_row(source, hour, large, requests))
        await self._session.execute(
            stmt.on_conflict_do_update(
                index_elements=[
                    RequestUsageRow.source,
                    RequestUsageRow.hour,
                    RequestUsageRow.large,
                ],
                set_={"requests": RequestUsageRow.requests + stmt.excluded.requests},
            )
        )

    async def by_hour(
        self, source: TaskSource, since: datetime, *, large: bool | None = None
    ) -> dict[datetime, int]:
        stmt = select(RequestUsageRow.hour, func.sum(RequestUsageRow.requests)).where(
            RequestUsageRow.source == source, RequestUsageRow.hour >= since
        )
        if large is not None:
            stmt = stmt.where(RequestUsageRow.large == large)
        rows = await self._session.execute(stmt.group_by(RequestUsageRow.hour))
        return {hour: int(requests) for hour, requests in rows}

    async def totals(self, since: datetime) -> dict[tuple[TaskSource, bool], int]:
        keys = (RequestUsageRow.source, RequestUsageRow.large)
        stmt = (
            select(*keys, func.sum(RequestUsageRow.requests))
            .where(RequestUsageRow.hour >= since)
            .group_by(*keys)
        )
        rows = await self._session.execute(stmt)
        return {(TaskSource(source), large): int(total) for source, large, total in rows}
