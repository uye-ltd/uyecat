"""Asking for stored responses to be parsed again, and the side of it a worker sees."""

from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from uuid import uuid4

import structlog

from uyemanager.jobs.errors import (
    WORKER_LOST,
)
from uyemanager.jobs.models import (
    LeaseLostError,
)
from uyemanager.jobs.notices import (
    reparse_failed,
)
from uyemanager.jobs.ports import (
    JobUnitOfWork,
    JobUnitOfWorkFactory,
)
from uyemanager.jobs.reparse import (
    ReparseRecord,
    end,
    give_back,
    request,
    start,
)
from uyemanager.jobs.work_queue import (
    LEASE,
)

log = structlog.get_logger(__name__)


class ReparseRequestsUseCase:
    """What the user does: ask for a run, and see how it goes."""

    def __init__(
        self,
        uow_factory: JobUnitOfWorkFactory,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    async def show(self) -> ReparseRecord:
        async with self._uow_factory() as uow:
            return await uow.reparse.read()

    async def request(self) -> ReparseRecord:
        async with self._uow_factory() as uow:
            record = request(await uow.reparse.read(lock=True), self._clock())
            await uow.reparse.save(record)
            await uow.commit()
        return record


class ReparseQueue:
    """The side a worker sees. Every call is one short transaction."""

    def __init__(
        self,
        uow_factory: JobUnitOfWorkFactory,
        worker: str,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._uow_factory = uow_factory
        self._worker = worker
        self._clock = clock

    async def claim(self) -> str | None:
        """Take the run that was asked for and return the lease, or nothing."""
        now = self._clock()
        async with self._uow_factory() as uow:
            seen = await uow.reparse.read()
        if not seen.under_way:
            return None
        owner = f"{self._worker}/{uuid4().hex[:12]}"
        async with self._uow_factory() as uow:
            record = await uow.reparse.read(lock=True)
            if record.heartbeat_at is not None:
                if now - record.heartbeat_at > LEASE:
                    # One that kills its worker must not be started for ever.
                    await self._ended(uow, record, now, WORKER_LOST)
                    await uow.commit()
                    log.warning("reparse taken back from a lost worker")
                return None
            if record.requested_at is None:
                return None
            await uow.reparse.save(start(record, owner, now))
            await uow.commit()
        return owner

    async def heartbeat(self, owner: str, done: int, total: int | None) -> None:
        """Keep the lease and note how far the run is.

        Raises:
            LeaseLostError: another worker may be reading.
        """
        await self._change(
            owner,
            lambda record: replace(record, heartbeat_at=self._clock(), done=done, total=total),
        )

    async def finish(
        self, owner: str, done: int, total: int | None, error: str | None = None
    ) -> None:
        async with self._uow_factory() as uow:
            record = replace(await self._held(uow, owner), done=done, total=total)
            await self._ended(uow, record, self._clock(), error)
            await uow.commit()

    async def give_back(self, owner: str) -> None:
        await self._change(owner, give_back)

    async def _change(self, owner: str, change: Callable[[ReparseRecord], ReparseRecord]) -> None:
        async with self._uow_factory() as uow:
            await uow.reparse.save(change(await self._held(uow, owner)))
            await uow.commit()

    @staticmethod
    async def _held(uow: JobUnitOfWork, owner: str) -> ReparseRecord:
        record = await uow.reparse.read(lock=True)
        if record.lease_owner != owner:
            raise LeaseLostError("the reparse was taken back")
        return record

    @staticmethod
    async def _ended(
        uow: JobUnitOfWork, record: ReparseRecord, now: datetime, error: str | None
    ) -> None:
        await uow.reparse.save(end(record, now, error))
        if error:
            await uow.notices.add(reparse_failed(now))
