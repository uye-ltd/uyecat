from typing import Annotated

import structlog
from rich.table import Table
from typer import Context, Option, Typer

from spotify_scraper.app.backfill import BackfillReport, BackfillUseCase
from spotify_scraper.cli.runner import resolve_format, run_with_context
from spotify_scraper.core.container import AppContext
from spotify_scraper.utils.console import get_console
from spotify_scraper.utils.output import render_output

app = Typer(help="Re-derive stored entities from saved API responses.")
console = get_console()
log = structlog.get_logger(__name__)


@app.callback(invoke_without_command=True)
def backfill(
    ctx: Context,
    endpoint: Annotated[
        str | None,
        Option("--endpoint", "-e", help="Only replay this endpoint, e.g. /me/tracks."),
    ] = None,
    dry_run: Annotated[
        bool,
        Option("--dry-run", help="Report what would be written without writing it."),
    ] = False,
) -> None:
    """Replay saved payloads through the current mappers.

    Makes no API calls, so it works with an exhausted quota. It fills in attributes only —
    no task is recorded and no provenance links are added, because nothing new is found.
    """
    if ctx.invoked_subcommand is not None:
        return
    fmt = resolve_format(ctx)

    async def handler(context: AppContext) -> BackfillReport:
        return await BackfillUseCase(context.uow_factory, decoder=context.decoder).execute(
            endpoint=endpoint, dry_run=dry_run
        )

    report = run_with_context(handler)
    render_output(report.as_dict(), fmt, text_render=lambda: _render(report))


def _render(report: BackfillReport) -> None:
    title = "Backfill (dry run)" if report.dry_run else "Backfill"
    table = Table(title=title, show_header=False)
    table.add_row("payloads read", str(report.payloads_read))
    if report.payloads_skipped:
        table.add_row("skipped (no handler)", str(report.payloads_skipped))
    for key, value in sorted(report.counters.items()):
        table.add_row(key, str(value))
    console.print(table)
