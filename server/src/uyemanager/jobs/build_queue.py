"""Asking for a catalog build, and the side of it a worker sees."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import structlog

from uyemanager.app.build_catalog import (
    BuildReason,
    BuildStatus,
    BuildStatusUseCase,
)
from uyemanager.domain.catalog_ports import (
    CatalogUnitOfWorkFactory,
)
from uyemanager.jobs.builds import (
    BuildRecord,
    end,
    give_back,
    is_time,
    request,
    start,
)
from uyemanager.jobs.errors import (
    WORKER_LOST,
)
from uyemanager.jobs.models import (
    LeaseLostError,
)
from uyemanager.jobs.notices import (
    build_failed,
)
from uyemanager.jobs.ports import (
    JobUnitOfWork,
    JobUnitOfWorkFactory,
)
from uyemanager.jobs.settings import (
    read_settings,
)
from uyemanager.jobs.work_queue import (
    LEASE,
)

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class BuildOverview:
    """The state of the catalog and its builds, for people."""

    # The last good build, also one from the command line.
    built_at: datetime | None
    # Why the catalog is behind what is stored; empty when it is not.
    reasons: tuple[BuildReason, ...]
    requested_at: datetime | None
    running_since: datetime | None
    # Of the last build a worker has ended.
    finished_at: datetime | None
    error: str | None
    # Before then none starts unasked.
    next_at: datetime | None

    @property
    def due(self) -> bool:
        return bool(self.reasons)


class CatalogBuildsUseCase:
    """What the user does with builds: ask for one, and see how it goes.

    To see whether a build is due takes a look through all the changes noted since the last one.
    For an interface that asks every few seconds the answer is kept for *status_age*, and no
    longer than until a worker ends another build.
    """

    def __init__(
        self,
        uow_factory: JobUnitOfWorkFactory,
        catalog_uow_factory: CatalogUnitOfWorkFactory,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        status_age: timedelta = timedelta(),
    ) -> None:
        self._uow_factory = uow_factory
        self._status = BuildStatusUseCase(catalog_uow_factory)
        self._clock = clock
        self._status_age = status_age
        # The status seen last, when, and the end of the build it was seen after.
        self._seen: tuple[BuildStatus, datetime, datetime | None] | None = None

    async def request(self) -> BuildOverview:
        """Ask the worker to build now. It does nothing if nothing has changed."""
        async with self._uow_factory() as uow:
            record = request(await uow.builds.read(lock=True), self._clock())
            await uow.builds.save(record)
            await uow.commit()
        return await self.show()

    async def show(self, *, fresh: bool = False) -> BuildOverview:
        """Return how builds go. With *fresh* whether one is due is looked up anew."""
        async with self._uow_factory() as uow:
            record = await uow.builds.read()
        if fresh:
            self._seen = None
        status = await self._status_after(record.finished_at)
        return BuildOverview(
            built_at=status.built_at,
            reasons=status.reasons,
            requested_at=record.requested_at,
            running_since=record.started_at if record.lease_owner else None,
            finished_at=record.finished_at,
            error=record.error,
            next_at=record.next_at,
        )

    async def _status_after(self, finished_at: datetime | None) -> BuildStatus:
        now = self._clock()
        if self._seen:
            status, seen_at, seen_after = self._seen
            if seen_after == finished_at and now - seen_at < self._status_age:
                return status
        status = await self._status.execute()
        self._seen = status, now, finished_at
        return status


class BuildQueue:
    """The side of the builds a worker sees. Every call is one short transaction, or two."""

    def __init__(
        self,
        uow_factory: JobUnitOfWorkFactory,
        catalog_uow_factory: CatalogUnitOfWorkFactory,
        worker: str,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._uow_factory = uow_factory
        self._status = BuildStatusUseCase(catalog_uow_factory)
        self._worker = worker
        self._clock = clock

    async def claim(self, *, unasked: bool) -> str | None:
        """Take the build that was asked for and return the lease, or nothing.

        With *unasked* also see whether it is time for one, which takes a few more queries.
        """
        now = self._clock()
        async with self._uow_factory() as uow:
            seen = await uow.builds.read()
        if seen.heartbeat_at is not None:
            if now - seen.heartbeat_at > LEASE:
                await self._take_back(seen, now)
            return None
        if seen.requested_at is None and not (unasked and await self._is_time(seen, now)):
            return None
        owner = f"{self._worker}/{uuid4().hex[:12]}"
        async with self._uow_factory() as uow:
            if await uow.builds.read(lock=True) != seen:
                return None  # another worker was faster, or the user has just asked
            await uow.builds.save(start(seen, owner, now))
            await uow.commit()
        return owner

    async def heartbeat(self, owner: str) -> None:
        """Keep the lease.

        Raises:
            LeaseLostError: another worker may be building.
        """
        await self._change(owner, lambda record: replace(record, heartbeat_at=self._clock()))

    async def finish(self, owner: str, error: str | None = None) -> None:
        async with self._uow_factory() as uow:
            record = await self._held(uow, owner)
            await self._ended(uow, record, self._clock(), error)
            await uow.commit()

    async def give_back(self, owner: str) -> None:
        """Hand back a build that was stopped, for whoever comes next to start it over."""
        await self._change(owner, give_back)

    async def _is_time(self, record: BuildRecord, now: datetime) -> bool:
        async with self._uow_factory() as uow:
            settings = read_settings(await uow.settings.read())
            busy = await uow.jobs.has_work(now)
        return is_time(
            record,
            await self._status.execute(),
            busy=busy,
            max_age=timedelta(hours=settings.catalog_max_age_hours),
            now=now,
        )

    async def _take_back(self, seen: BuildRecord, now: datetime) -> None:
        """Count the build of a worker that died as failed, or one that kills it would go on so."""
        async with self._uow_factory() as uow:
            if await uow.builds.read(lock=True) == seen:
                await self._ended(uow, seen, now, WORKER_LOST)
                await uow.commit()
                log.warning("catalog build taken back from a lost worker")

    async def _change(self, owner: str, change: Callable[[BuildRecord], BuildRecord]) -> None:
        async with self._uow_factory() as uow:
            await uow.builds.save(change(await self._held(uow, owner)))
            await uow.commit()

    @staticmethod
    async def _held(uow: JobUnitOfWork, owner: str) -> BuildRecord:
        record = await uow.builds.read(lock=True)
        if record.lease_owner != owner:
            raise LeaseLostError("the catalog build was taken back")
        return record

    @staticmethod
    async def _ended(
        uow: JobUnitOfWork, record: BuildRecord, now: datetime, error: str | None
    ) -> None:
        await uow.builds.save(end(record, now, error))
        # Builds are tried again by themselves; only the first failure of a row is news.
        if error and not record.failures:
            await uow.notices.add(build_failed(now))
