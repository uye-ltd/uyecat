"""Bridges Typer's synchronous commands to the async application layer."""

import asyncio
import signal
from collections.abc import Awaitable, Callable, Iterator, Sequence
from contextlib import AbstractAsyncContextManager, contextmanager
from typing import Protocol

import structlog
import typer
from rich.markup import escape

from uyecat.app.stop import (
    NO_LIMITS,
    RunLimits,
    StopController,
    StopReason,
)
from uyecat.domain.errors import (
    ScraperError,
)
from uyemanager.core.container import (
    AppContext,
    AuthMode,
    BandcampContext,
    CatalogContext,
    DiscogsContext,
    app_context,
    bandcamp_context,
    catalog_context,
    discogs_context,
)
from uyemanager.core.settings import (
    Settings,
    get_settings,
)
from uyemanager.utils.console import (
    get_error_console,
)
from uyemanager.utils.output import (
    OutputFormat,
)

log = structlog.get_logger(__name__)


def resolve_format(ctx: typer.Context) -> OutputFormat:
    if ctx.obj:
        value = ctx.obj.get("output_format", OutputFormat.text)
        return OutputFormat(value)
    return OutputFormat.text


class _Stoppable(Protocol):
    @property
    def stop(self) -> StopController: ...


def _run[C: _Stoppable, T](
    open_context: Callable[[], AbstractAsyncContextManager[C]],
    handler: Callable[[C], Awaitable[T]],
) -> T:
    """Run *handler* inside a context, stopping cleanly on signals and mapping errors."""

    async def main() -> T:
        async with open_context() as context:
            with stop_on_signals(context.stop):
                return await handler(context)

    try:
        return asyncio.run(main())
    except ScraperError as exc:
        get_error_console().print(f"[danger]{escape(str(exc))}[/danger]")
        raise typer.Exit(1) from exc


def run_with_context[T](
    handler: Callable[[AppContext], Awaitable[T]],
    *,
    settings: Settings | None = None,
    auth: AuthMode = AuthMode.app,
    scopes: Sequence[str] = (),
    limits: RunLimits = NO_LIMITS,
) -> T:
    """Run *handler* inside a wired application context, mapping errors to exit codes."""
    return _run(
        lambda: app_context(settings or get_settings(), auth=auth, scopes=scopes, limits=limits),
        handler,
    )


def run_with_discogs[T](
    handler: Callable[[DiscogsContext], Awaitable[T]],
    *,
    settings: Settings | None = None,
    limits: RunLimits = NO_LIMITS,
    needs_token: bool = True,
) -> T:
    """Like ``run_with_context`` for Discogs commands, which need no Spotify credentials."""
    return _run(
        lambda: discogs_context(settings or get_settings(), limits=limits, needs_token=needs_token),
        handler,
    )


def run_with_bandcamp[T](
    handler: Callable[[BandcampContext], Awaitable[T]],
    *,
    settings: Settings | None = None,
    limits: RunLimits = NO_LIMITS,
) -> T:
    """Like ``run_with_context`` for Bandcamp commands, which need no Spotify credentials."""
    return _run(lambda: bandcamp_context(settings or get_settings(), limits=limits), handler)


def run_with_catalog[T](
    handler: Callable[[CatalogContext], Awaitable[T]],
    *,
    settings: Settings | None = None,
) -> T:
    """Like ``run_with_context`` for catalog commands, which work offline."""
    return _run(lambda: catalog_context(settings or get_settings()), handler)


@contextmanager
def stop_on_signals(stop: StopController) -> Iterator[None]:
    """Turn the first Ctrl-C into a request to stop cleanly; leave the second to Python.

    A long sweep is worth finishing the current item for: the alternative is a killed
    process whose task row stays ``running`` forever with nothing recorded on it.
    """
    loop = asyncio.get_running_loop()
    installed: list[signal.Signals] = []

    def handle(received: signal.Signals) -> None:
        loop.remove_signal_handler(received)  # a second press gets the default behaviour
        stop.request(StopReason.interrupted)
        get_error_console().print(
            "[warning]finishing the current item, then stopping; press again to abort[/warning]"
        )

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, handle, sig)
        except NotImplementedError, RuntimeError:  # unsupported platform or thread
            continue
        installed.append(sig)
    try:
        yield
    finally:
        for sig in installed:
            loop.remove_signal_handler(sig)
