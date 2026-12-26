"""Parses stored responses again when the user asks for it.

It only writes rows of the sources, so scans and builds go on beside it, and it sends no requests.
"""

from collections.abc import Awaitable, Callable
from typing import NamedTuple

from uyecat.app.stop import (
    StopController,
    StopReason,
)
from uyecat.app.tasks import (
    describe_safely,
)
from uyemanager.app.reparse import (
    Progress,
)
from uyemanager.jobs.reparse_queue import (
    ReparseQueue,
)
from uyemanager.worker.failures import (
    log_failure,
)
from uyemanager.worker.leases import (
    report_end,
    run_leased,
)


class _End(NamedTuple):
    stopped: bool = False
    error: str | None = None


class ReparseWorker:
    """Runs one reparse at a time. One that fails is noted, and never an error here."""

    def __init__(
        self,
        queue: ReparseQueue,
        reparse: Callable[[StopController, Progress], Awaitable[None]],
        *,
        heartbeat: float = 5.0,
    ) -> None:
        self._queue = queue
        self._reparse = reparse
        self._heartbeat = heartbeat
        self._stop = StopController()
        self._done = 0
        self._total: int | None = None

    def interrupt(self) -> None:
        """Ask it to end after the page at hand, also a run that is about to begin."""
        self._stop.request(StopReason.interrupted)

    async def work(self) -> bool:
        lease = await self._queue.claim()
        if lease is None:
            return False
        self._done, self._total = 0, None
        end = await run_leased(
            self._attempt,
            lambda: self._queue.heartbeat(lease, self._done, self._total),
            every=self._heartbeat,
        )
        if end is not None:
            await report_end(lambda: self._report(lease, end), pause=self._heartbeat)
        return True

    def _progress(self, done: int, total: int) -> None:
        self._done, self._total = done, total

    async def _attempt(self) -> _End:
        try:
            await self._reparse(self._stop, self._progress)
        except Exception as exc:  # noqa: BLE001 - it must not stop the scans
            log_failure("reparse failed", exc)
            return _End(error=describe_safely(exc))
        return _End(stopped=self._stop.check() is not None)

    async def _report(self, lease: str, end: _End) -> None:
        if end.stopped:
            await self._queue.give_back(lease)
        else:
            await self._queue.finish(lease, self._done, self._total, end.error)
