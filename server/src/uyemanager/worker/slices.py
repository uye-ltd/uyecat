"""One slice of a step, from its lease to the outcome the queue is told."""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

import structlog

from uyecat.app.stop import (
    StopController,
    StopReason,
)
from uyemanager.app.resume import (
    ResumeReport,
)
from uyemanager.jobs.models import (
    JobStep,
)
from uyemanager.jobs.transitions import (
    Outcome,
)
from uyemanager.jobs.work_queue import (
    Lease,
    WorkQueue,
)
from uyemanager.worker.failures import (
    log_failure,
)
from uyemanager.worker.leases import (
    report_end,
    run_leased,
)
from uyemanager.worker.outcomes import (
    outcome_of_error,
    outcome_of_report,
)

log = structlog.get_logger(__name__)


class SliceRun:
    """What a slice has done so far, and the way to stop it. Also its ``ProgressReporter``."""

    def __init__(self, step: JobStep) -> None:
        # What earlier slices did stands until this one has reported it again.
        self.done = step.done
        self.total = step.total
        self._started = False
        self._stop: StopController | None = None
        self._interrupted = False
        self._reported = 0

    def attach(self, stop: StopController) -> None:
        """Connect the controller of the run, which exists only once its clients are open."""
        self._stop = stop
        if self._interrupted:
            stop.request(StopReason.interrupted)

    def interrupt(self) -> None:
        """Ask the slice to end at its next safe boundary."""
        self._interrupted = True
        if self._stop is not None:
            self._stop.request(StopReason.interrupted)

    @property
    def resets_at(self) -> datetime | None:
        return self._stop.resets_at if self._stop else None

    @property
    def unreported(self) -> int:
        """Requests sent that the queue has not been told of."""
        return (self._stop.requests if self._stop else 0) - self._reported

    def note_reported(self, requests: int) -> None:
        self._reported += requests

    def set_total(self, total: int) -> None:
        self._start()
        self.total = total

    def advance(self, step: int = 1) -> None:
        self._start()
        self.done += step

    def _start(self) -> None:
        if not self._started:
            self._started = True
            self.done, self.total = 0, None


class SliceWorker:
    """Runs slices. What goes wrong in one is its outcome, and never an error here."""

    def __init__(
        self,
        queue: WorkQueue,
        run_step: Callable[[Lease, SliceRun], Awaitable[ResumeReport]],
        *,
        heartbeat: float = 5.0,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._queue = queue
        self._run_step = run_step
        self._heartbeat = heartbeat
        self._clock = clock
        self._runs: set[SliceRun] = set()
        self._interrupted = False

    def interrupt(self) -> None:
        """Ask every slice to end, also one that is about to begin."""
        self._interrupted = True
        for run in self._runs:
            run.interrupt()

    async def work(self, lease: Lease) -> None:
        step = lease.step
        run = SliceRun(step)
        if self._interrupted:
            run.interrupt()
        self._runs.add(run)
        with structlog.contextvars.bound_contextvars(
            job=str(step.job_id), step=step.id, source=step.source.value, kind=step.kind.value
        ):
            try:
                log.info("slice started", max_requests=lease.max_requests)
                outcome = await run_leased(
                    lambda: self._attempt(lease, run),
                    lambda: self._report(lease, run),
                    every=self._heartbeat,
                )
                if outcome is not None:
                    await report_end(
                        lambda: self._settle(lease, run, outcome), pause=self._heartbeat
                    )
            finally:
                self._runs.discard(run)

    async def _attempt(self, lease: Lease, run: SliceRun) -> Outcome:
        # A use case that goes on with a task changes its counters.
        before = dict(lease.task.counters)
        try:
            report = await self._run_step(lease, run)
        except Exception as exc:  # noqa: BLE001 - one broken step must not stop the others
            log_failure("step raised an error", exc)
            return outcome_of_error(exc, self._clock())
        return outcome_of_report(report, before, resets_at=run.resets_at, now=self._clock())

    async def _report(self, lease: Lease, run: SliceRun) -> None:
        requests = run.unreported
        asked = await self._queue.heartbeat(
            lease, done=run.done, total=run.total, requests=requests
        )
        run.note_reported(requests)
        if asked:
            log.info("asked to stop", request=asked.value)
            run.interrupt()

    async def _settle(self, lease: Lease, run: SliceRun, outcome: Outcome) -> None:
        job = await self._queue.settle(
            lease, outcome, done=run.done, total=run.total, requests=run.unreported
        )
        log.info(
            "slice ended",
            result=outcome.result.value,
            error=outcome.error,
            until=outcome.until.isoformat() if outcome.until else None,
            done=run.done,
            total=run.total,
            job_state=job.state.value,
        )
