"""A sign of life for the health check of a container, which has no address to ask.

The worker touches a file from its event loop. A database or a source that is away does not matter
here: the worker waits for it, and a restart would not help.
"""

import time
from pathlib import Path
from typing import Final

# Seconds. Several signs, for the moments when a catalog build keeps the event loop busy.
_FRESH: Final = 60.0


def show_life(path: Path) -> None:
    path.touch()


def is_alive(path: Path) -> bool:
    try:
        return time.time() - path.stat().st_mtime < _FRESH
    except FileNotFoundError:
        return False
