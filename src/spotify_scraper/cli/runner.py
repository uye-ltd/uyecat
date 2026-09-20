"""Bridges Typer's synchronous commands to the async application layer."""

import asyncio
import signal
from collections.abc import Awaitable, Callable, Iterator, Sequence
from contextlib import contextmanager

import structlog
import typer

from spotify_scraper.application.stop import NO_LIMITS, RunLimits, StopController, StopReason
from spotify_scraper.core.container import AppContext, AuthMode, app_context
from spotify_scraper.core.settings import Settings, get_settings
from spotify_scraper.domain.errors import ScraperError
from spotify_scraper.utils.console import get_console
from spotify_scraper.utils.output import OutputFormat

log = structlog.get_logger(__name__)


def resolve_format(ctx: typer.Context) -> OutputFormat:
    if ctx.obj:
        value = ctx.obj.get("output_format", OutputFormat.text)
        return OutputFormat(value)
    return OutputFormat.text


def run_with_context[T](
    handler: Callable[[AppContext], Awaitable[T]],
    *,
    settings: Settings | None = None,
    auth: AuthMode = AuthMode.app,
    scopes: Sequence[str] = (),
    limits: RunLimits = NO_LIMITS,
) -> T:
    """Run *handler* inside a wired application context, mapping errors to exit codes."""

    async def main() -> T:
        async with app_context(
            settings or get_settings(), auth=auth, scopes=scopes, limits=limits
        ) as context:
            with stop_on_signals(context.stop):
                return await handler(context)

    try:
        return asyncio.run(main())
    except ScraperError as exc:
        get_console().print(f"[danger]{exc}[/danger]")
        raise typer.Exit(1) from exc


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
        get_console().print(
            "[warning]finishing the current item, then stopping; press again to abort[/warning]"
        )

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, handle, sig)
        except (NotImplementedError, RuntimeError):  # unsupported platform or thread
            continue
        installed.append(sig)
    try:
        yield
    finally:
        for sig in installed:
            loop.remove_signal_handler(sig)
