from typing import Any

import asyncpg  # type: ignore[import-untyped]
from sqlalchemy import Dialect, Engine, ExceptionContext, event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from uyecat.domain.errors import (
    DatabaseUnavailableError,
)
from uyemanager.core.settings import (
    DbSettings,
)


def create_engine(settings: DbSettings) -> AsyncEngine:
    engine = create_async_engine(
        settings.dsn(),
        echo=settings.echo,
        pool_size=settings.pool_size,
        max_overflow=settings.max_overflow,
        pool_pre_ping=True,
        # They hold what is stored, Discogs data included, and errors end up in the log.
        hide_parameters=True,
    )
    report_unavailable(engine.sync_engine)
    return engine


def report_unavailable(engine: Engine) -> None:
    """Raise ``DatabaseUnavailableError`` where the driver would let its own errors through.

    A failed connect surfaces as whatever the socket or the server said, which the command
    line would show as a traceback of several hundred lines.
    """
    address = f"{engine.url.host}:{engine.url.port}/{engine.url.database}"

    def connect(dialect: Dialect, _record: object, args: Any, kwargs: Any) -> Any:  # noqa: ANN401
        try:
            return dialect.connect(*args, **kwargs)
        except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError) as exc:
            reason = str(exc) or type(exc).__name__
            message = f"cannot connect to the database at {address}: {reason}"
            raise DatabaseUnavailableError(message) from exc

    def handle_error(context: ExceptionContext) -> None:
        if context.is_disconnect and not context.is_pre_ping:
            # Without the driver's text, which quotes the statement and its parameters.
            raise DatabaseUnavailableError(f"lost the connection to the database at {address}")

    event.listen(engine, "do_connect", connect)
    event.listen(engine, "handle_error", handle_error)


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
