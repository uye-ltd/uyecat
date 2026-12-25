"""Working under a lease: say again and again that the work goes on, and stop when it was lost."""

import asyncio
from collections.abc import Awaitable, Callable

import structlog

from uyemanager.jobs.models import (
    LeaseLostError,
)
from uyemanager.worker.failures import (
    log_failure,
)

log = structlog.get_logger(__name__)


async def happens(event: asyncio.Event, *, within: float) -> bool:
    """Wait for *event* so many seconds and say whether it has happened."""
    try:
        async with asyncio.timeout(within):
            await event.wait()
    except TimeoutError:
        return False
    return True


async def run_leased[T](
    work: Callable[[], Awaitable[T]], heartbeat: Callable[[], Awaitable[None]], *, every: float
) -> T | None:
    """Run *work* with a *heartbeat* beside it. None when the lease was lost: *work* is cancelled.

    Otherwise a heartbeat that has begun is waited for, as it may have been counted already. One
    that fails is tried again at its next turn: a database that is away does not end the work.
    """
    over = asyncio.Event()

    async def attempt() -> T:
        try:
            return await work()
        finally:
            over.set()

    async def beat(task: asyncio.Task[T]) -> None:
        while not await happens(over, within=every):
            try:
                await heartbeat()
            except LeaseLostError as exc:
                log.warning("lease lost, stopping", error=str(exc))
                task.cancel()
                return
            except Exception as exc:  # noqa: BLE001 - whatever it is, the work is not at fault
                log_failure("heartbeat failed", exc)

    async with asyncio.TaskGroup() as tasks:
        task = tasks.create_task(attempt())
        tasks.create_task(beat(task))
    return None if task.cancelled() else task.result()


async def report_end(report: Callable[[], Awaitable[object]], *, pause: float) -> None:
    """Say how the work ended, for as long as it takes a database that is away to come back.

    After the time of the lease somebody else has taken the work back, and there is nothing to say.
    """
    while True:
        try:
            await report()
        except LeaseLostError as exc:
            log.warning("lease lost before the end was stored", error=str(exc))
        except Exception as exc:  # noqa: BLE001 - see above
            log_failure("could not store how the work ended", exc)
            await asyncio.sleep(pause)
            continue
        return
