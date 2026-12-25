"""Builds the catalog when it is asked for or its time has come.

Scans go on beside a build. It reads the sources in one snapshot and locks no row of theirs, and
what a scan commits meanwhile is noted as a change, so that the next build picks it up. Holding the
scans back would only lose the minutes, as they mostly wait for the network.
"""

from collections.abc import Awaitable, Callable
from time import monotonic
from typing import Final, NamedTuple

import structlog

from uyecat.app.stop import (
    StopController,
    StopReason,
)
from uyecat.app.tasks import (
    describe_safely,
)
from uyecat.domain.errors import (
    CatalogBuildStoppedError,
)
from uyemanager.app.build_catalog import (
    CatalogBuildReport,
)
from uyemanager.jobs.build_queue import (
    BuildQueue,
)
from uyemanager.worker.failures import (
    log_failure,
)
from uyemanager.worker.leases import (
    report_end,
    run_leased,
)

log = structlog.get_logger(__name__)

# Seconds between two looks at whether it is time for a build. A request is seen at every turn.
LOOK_EVERY: Final = 60.0


class _End(NamedTuple):
    stopped: bool = False
    error: str | None = None


class BuildWorker:
    """Runs builds. One that fails is noted, and never an error here."""

    def __init__(
        self,
        queue: BuildQueue,
        build: Callable[[StopController], Awaitable[CatalogBuildReport]],
        *,
        heartbeat: float = 5.0,
        time_source: Callable[[], float] = monotonic,
    ) -> None:
        self._queue = queue
        self._build = build
        self._heartbeat = heartbeat
        self._time = time_source
        self._look_at = time_source()
        self._stop = StopController()

    def interrupt(self) -> None:
        """Ask the build to end at its next safe boundary, also one that is about to begin."""
        self._stop.request(StopReason.interrupted)

    async def work(self) -> bool:
        """Build if there is a reason to, and say whether there was."""
        unasked = self._time() >= self._look_at
        if unasked:
            self._look_at = self._time() + LOOK_EVERY
        lease = await self._queue.claim(unasked=unasked)
        if lease is None:
            return False
        end = await run_leased(
            self._attempt, lambda: self._queue.heartbeat(lease), every=self._heartbeat
        )
        if end is not None:
            await report_end(lambda: self._report(lease, end), pause=self._heartbeat)
        return True

    async def _attempt(self) -> _End:
        try:
            report = await self._build(self._stop)
        except CatalogBuildStoppedError:
            return _End(stopped=True)
        except Exception as exc:  # noqa: BLE001 - it must not stop the scans
            log_failure("catalog build failed", exc)
            return _End(error=describe_safely(exc))
        log.info("catalog build ended", skipped=report.skipped, counters=report.counters)
        return _End()

    async def _report(self, lease: str, end: _End) -> None:
        if end.stopped:
            await self._queue.give_back(lease)
        else:
            await self._queue.finish(lease, end.error)
