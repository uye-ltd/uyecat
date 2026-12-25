import asyncio
import logging
import os
from typing import Annotated

import typer
from typer import Option

from uyemanager.core.settings import (
    get_settings,
)
from uyemanager.worker.alive import (
    is_alive,
)
from uyemanager.worker.serve import (
    serve,
)


def worker(
    check: Annotated[
        bool, Option("--check", help="Only say by the exit code whether a worker is alive here.")
    ] = False,
) -> None:
    """Run the jobs of the queue and the catalog builds until stopped.

    Ctrl-C or SIGTERM lets the current items finish; a second one does not wait for them. What was
    interrupted goes on with the next start.
    """
    settings = get_settings()
    if check:
        raise typer.Exit(0 if is_alive(settings.worker.alive_file) else 1)
    with asyncio.Runner() as runner:
        if not runner.run(serve(settings)):
            _leave()


def _leave() -> None:
    """End the process now: Python would wait for the thread that matches the catalog."""
    logging.shutdown()
    os._exit(1)
