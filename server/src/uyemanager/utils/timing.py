from collections.abc import Iterator
from contextlib import contextmanager
from time import perf_counter

from structlog.typing import FilteringBoundLogger


@contextmanager
def log_duration(log: FilteringBoundLogger, step: str) -> Iterator[None]:
    """Log how long the block took, unless it raises."""
    started = perf_counter()
    yield
    log.info("step finished", step=step, seconds=round(perf_counter() - started, 1))
