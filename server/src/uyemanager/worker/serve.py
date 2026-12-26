"""Wires a worker to the database and to the signals of its process."""

import asyncio
import os
import signal
import socket
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import partial

from uyecat.app.stop import (
    StopController,
)
from uyemanager.app.build_catalog import (
    BuildCatalogUseCase,
    CatalogBuildReport,
)
from uyemanager.app.reparse import (
    Progress,
)
from uyemanager.core.container import (
    jobs_context,
    notification_sender,
    reparse_context,
)
from uyemanager.core.settings import (
    Settings,
)
from uyemanager.worker.alive import (
    show_life,
)
from uyemanager.worker.builds import (
    BuildWorker,
)
from uyemanager.worker.reparse import (
    ReparseWorker,
)
from uyemanager.worker.slices import (
    SliceWorker,
)
from uyemanager.worker.steps import (
    StepRunner,
)
from uyemanager.worker.worker import (
    Worker,
)


async def serve(settings: Settings) -> bool:
    """Work until a signal. False when work was left behind; see ``Worker.run``."""
    name = f"{socket.gethostname()}:{os.getpid()}"
    alive_file = settings.worker.alive_file
    async with jobs_context(settings) as context:

        async def build(stop: StopController) -> CatalogBuildReport:
            return await BuildCatalogUseCase(context.catalog_uow_factory, stop=stop).execute()

        async def reparse(stop: StopController, progress: Progress) -> None:
            async with reparse_context(settings) as stored:
                await stored.execute(stop, progress)

        queue = context.work_queue(name)
        async with notification_sender(settings, context.uow_factory) as notices:
            worker = Worker(
                queue,
                SliceWorker(queue, StepRunner(settings)),
                BuildWorker(context.build_queue(name), build),
                ReparseWorker(context.reparse_queue(name), reparse),
                notices=notices,
                poll_interval=settings.worker.poll_interval,
                stop_timeout=settings.worker.stop_timeout,
                sign_of_life=partial(show_life, alive_file),
            )
            try:
                with _on_signals(worker.stop):
                    return await worker.run()
            finally:
                alive_file.unlink(missing_ok=True)


@contextmanager
def _on_signals(stop: Callable[[], None]) -> Iterator[None]:
    loop = asyncio.get_running_loop()
    signals = (signal.SIGINT, signal.SIGTERM)
    for received in signals:
        loop.add_signal_handler(received, stop)
    try:
        yield
    finally:
        for received in signals:
            loop.remove_signal_handler(received)
