"""Runs the API with uvicorn."""

import uvicorn
from fastapi import FastAPI

import uyecat
import uyemanager
from uyemanager.api.main import (
    create_app,
)
from uyemanager.utils.log import (
    setup_logging,
)

# How long requests under way may take to end after a signal; below the grace period of Docker.
_SHUTDOWN_TIMEOUT = 8


def app_factory() -> FastAPI:
    """Build the application in the process that serves, which a reload starts anew."""
    setup_logging()
    return create_app()


def run_server(*, host: str, port: int, reload: bool = False) -> None:
    packages = (uyemanager.__path__, uyecat.__path__)
    watched = [directory for package in packages for directory in package]
    uvicorn.run(
        "uyemanager.api.serve:app_factory",
        factory=True,
        host=host,
        port=port,
        reload=reload,
        reload_dirs=watched if reload else None,
        # Logging is ours, and the access log is written by the middleware, without queries.
        log_config=None,
        access_log=False,
        timeout_graceful_shutdown=_SHUTDOWN_TIMEOUT,
    )
