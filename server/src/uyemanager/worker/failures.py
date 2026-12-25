import traceback

import structlog

from uyecat.app.tasks import (
    describe_safely,
)
from uyecat.domain.errors import (
    ScraperError,
)

log = structlog.get_logger(__name__)


def log_failure(event: str, exc: Exception, **details: object) -> None:
    """Log an error the worker goes on after.

    An unexpected one comes with the lines it went through but without its text, which may quote
    stored Discogs content.
    """
    if isinstance(exc, ScraperError):
        log.warning(event, error=str(exc), **details)
        return
    where = "".join(traceback.format_tb(exc.__traceback__))
    log.error(event, error=describe_safely(exc), traceback=where, **details)
