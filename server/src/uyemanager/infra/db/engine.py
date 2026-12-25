from collections.abc import Mapping
from typing import Any, Final

import asyncpg  # type: ignore[import-untyped]
from sqlalchemy import Connection, Dialect, Engine, ExceptionContext, ExecutionContext, event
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

# A named prepared statement stays on the server connection it was made on, and through PgBouncer in
# transaction mode the next transaction may get another one. Without a name and a cache, asyncpg
# sends the statement along every time. Unique names, the other way SQLAlchemy describes, would
# pile up on the server, since nothing there resets a connection between transactions.
_UNNAMED_STATEMENTS: Final[Mapping[str, Any]] = {
    "statement_cache_size": 0,
    "prepared_statement_cache_size": 0,
    "prepared_statement_name_func": lambda: "",
}


def create_engine(settings: DbSettings) -> AsyncEngine:
    engine = create_async_engine(
        settings.dsn(),
        echo=settings.echo,
        pool_size=settings.pool_size,
        max_overflow=settings.max_overflow,
        pool_pre_ping=True,
        # They hold what is stored, Discogs data included, and errors end up in the log.
        hide_parameters=True,
        connect_args=_UNNAMED_STATEMENTS if settings.pgbouncer else {},
    )
    report_unavailable(engine.sync_engine)
    if settings.pgbouncer:
        event.listen(engine.sync_engine, "before_cursor_execute", _learn_types_of_streams)
    return engine


def _learn_types_of_streams(
    connection: Connection,
    _cursor: object,
    statement: str,
    _parameters: object,
    context: ExecutionContext,
    _many: bool,
) -> None:
    """Prepare a statement that is to be streamed once more, for its types only.

    asyncpg asks the server about a type it has not seen, which takes the place of the unnamed
    statement. It sends an ordinary one again after that, but not one it opens a cursor for.
    """
    if context.execution_options.get("stream_results"):
        driver: Any = connection.connection.dbapi_connection
        driver.run_async(lambda asyncpg_: asyncpg_.prepare(statement, name=""))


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
