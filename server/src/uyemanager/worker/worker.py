"""``uyecat worker``: runs the steps of the queue and the catalog builds, for as long as it lives.

One loop per source, since each has its own limits and one step at a time, one for the builds, one
for parsing stored responses again, one that sends the messages to the user and one that tidies up.
They share nothing but the way to stop: what fails in one is logged there and tried again after a
pause, and the others go on.

Several workers may run at once. The queue gives a step to one of them.
"""

import asyncio
from collections.abc import Awaitable, Callable
from functools import partial
from typing import Final

import structlog

from uyecat.domain.models import (
    TaskSource,
)
from uyemanager.jobs.outbox import (
    NotificationSender,
)
from uyemanager.jobs.work_queue import (
    WorkQueue,
)
from uyemanager.worker.builds import (
    BuildWorker,
)
from uyemanager.worker.failures import (
    log_failure,
)
from uyemanager.worker.leases import (
    happens,
)
from uyemanager.worker.reparse import (
    ReparseWorker,
)
from uyemanager.worker.slices import (
    SliceWorker,
)

log = structlog.get_logger(__name__)

SOURCES: Final = (TaskSource.spotify, TaskSource.discogs, TaskSource.bandcamp)
# Seconds between looks for dead workers and due repeats, for which nobody waits.
TIDY_EVERY: Final = 30.0
# Seconds between the signs of life; see ``alive.py``.
SIGN_EVERY: Final = 10.0
# The longest pause of a loop that fails time and again, as without a database.
_LONGEST_PAUSE: Final = 60.0
# How long work that is cancelled may take to roll back.
_LAST_MOMENT: Final = 1.0


class Worker:
    def __init__(
        self,
        queue: WorkQueue,
        slices: SliceWorker,
        builds: BuildWorker,
        reparse: ReparseWorker | None = None,
        *,
        notices: NotificationSender | None = None,
        poll_interval: float,
        stop_timeout: float,
        sign_of_life: Callable[[], None] = lambda: None,
    ) -> None:
        self._queue = queue
        self._slices = slices
        self._builds = builds
        self._reparse = reparse
        self._notices = notices
        self._poll_interval = poll_interval
        self._stop_timeout = stop_timeout
        self._sign_of_life = sign_of_life
        self._stopping = asyncio.Event()
        self._hurry = asyncio.Event()

    def stop(self) -> None:
        """Finish the current items and end; asked a second time, end without that."""
        if self._stopping.is_set():
            self._hurry.set()
            return
        log.info("worker stopping", timeout=self._stop_timeout)
        self._stopping.set()
        self._slices.interrupt()
        self._builds.interrupt()
        if self._reparse:
            self._reparse.interrupt()

    async def run(self) -> bool:
        """Work until it is stopped, and say whether everything was handed back.

        False means that the time was up or a second stop came. Then the leases run out and the next
        worker takes the work from there.
        """
        loops = asyncio.create_task(self._loops())
        out_of_time = asyncio.create_task(self._out_of_time())
        log.info("worker started")
        try:
            await asyncio.wait({loops, out_of_time}, return_when=asyncio.FIRST_COMPLETED)
            if loops.done():
                # A loop ends by itself only on a stop. If one broke, so must the whole worker: it
                # would look alive and do nothing for that source.
                loops.result()
                log.info("worker stopped")
                return True
            log.warning("worker stopped without waiting; its leases run out by themselves")
            return False
        finally:
            out_of_time.cancel()
            loops.cancel()
            await asyncio.wait({loops}, timeout=_LAST_MOMENT)

    async def _loops(self) -> None:
        await asyncio.gather(
            *(self._repeat(partial(self._work, source), source.value) for source in SOURCES),
            self._repeat(self._builds.work, "catalog"),
            *([self._repeat(self._reparse.work, "reparse")] if self._reparse else []),
            *([self._repeat(self._notices.send_next, "notifications")] if self._notices else []),
            self._repeat(self._tidy_up, "housekeeping", every=TIDY_EVERY),
            self._repeat(self._show_life, "sign of life", every=SIGN_EVERY),
        )

    async def _out_of_time(self) -> None:
        await self._stopping.wait()
        await happens(self._hurry, within=self._stop_timeout)

    async def _repeat(
        self, turn: Callable[[], Awaitable[bool]], name: str, *, every: float | None = None
    ) -> None:
        """Take turn after turn, with a pause after one that found nothing to do."""
        every = every or self._poll_interval
        failures = 0
        while not self._stopping.is_set():
            try:
                found = await turn()
                failures = 0
            except Exception as exc:  # noqa: BLE001 - the loop must outlive whatever it is
                failures += 1
                found = False
                log_failure("turn failed", exc, loop=name, failures=failures)
            if not found:
                longer = min(every * (1 << min(failures, 10)), _LONGEST_PAUSE)
                await happens(self._stopping, within=max(every, longer))

    async def _work(self, source: TaskSource) -> bool:
        lease = await self._queue.claim(source)
        if lease is None:
            return False
        await self._slices.work(lease)
        return True

    async def _tidy_up(self) -> bool:
        await self._queue.recover()
        for job in await self._queue.start_due():
            log.info("repeat started", job=str(job.id))
        return False

    async def _show_life(self) -> bool:
        self._sign_of_life()
        return False
