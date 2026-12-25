from typing import Annotated

import structlog
import typer
from rich.table import Table
from typer import Context, Option, Typer

from uyemanager.app.backfill import (
    BackfillReport,
    BackfillUseCase,
    BandcampBackfillUseCase,
    DiscogsBackfillUseCase,
)
from uyemanager.cli.presentation.stops import (
    FROM_THE_START,
    STARTS_OVER,
    add_stop_row,
)
from uyemanager.cli.runner import (
    resolve_format,
    run_with_bandcamp,
    run_with_context,
    run_with_discogs,
)
from uyemanager.core.container import (
    AppContext,
    BandcampContext,
    DiscogsContext,
)
from uyemanager.utils.console import (
    get_console,
)
from uyemanager.utils.output import (
    render_output,
)

app = Typer(help="Re-derive stored entities from saved API responses.")
console = get_console()
log = structlog.get_logger(__name__)


@app.callback(invoke_without_command=True)
def backfill(
    ctx: Context,
    source: Annotated[
        str,
        Option("--source", help="Stored source to replay: spotify (default), discogs or bandcamp."),
    ] = "spotify",
    endpoint: Annotated[
        str | None,
        Option("--endpoint", "-e", help="Only replay this Spotify endpoint, e.g. /me/tracks."),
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
    if source not in ("spotify", "discogs", "bandcamp"):
        raise typer.BadParameter("source must be 'spotify', 'discogs' or 'bandcamp'")
    if source != "spotify" and endpoint is not None:
        raise typer.BadParameter("--endpoint applies to the Spotify backfill only")
    fmt = resolve_format(ctx)

    if source == "bandcamp":

        async def bandcamp_handler(context: BandcampContext) -> BackfillReport:
            use_case = BandcampBackfillUseCase(
                context.uow_factory, context.parser, stop=context.stop
            )
            return await use_case.execute(dry_run=dry_run)

        report = run_with_bandcamp(bandcamp_handler)
    elif source == "discogs":

        async def discogs_handler(context: DiscogsContext) -> BackfillReport:
            use_case = DiscogsBackfillUseCase(
                context.uow_factory, context.decoder, stop=context.stop
            )
            return await use_case.execute(dry_run=dry_run)

        report = run_with_discogs(discogs_handler, needs_token=False)
    else:

        async def handler(context: AppContext) -> BackfillReport:
            use_case = BackfillUseCase(context.uow_factory, context.decoder, stop=context.stop)
            return await use_case.execute(endpoint=endpoint, dry_run=dry_run)

        report = run_with_context(handler)
    render_output(report.as_dict(), fmt, text_render=lambda: _render(report))


def _render(report: BackfillReport) -> None:
    title = "Backfill (dry run)" if report.dry_run else "Backfill"
    table = Table(title=title, show_header=False)
    table.add_row("payloads read", str(report.payloads_read))
    if report.payloads_skipped:
        table.add_row("payloads skipped", str(report.payloads_skipped))
    for key, value in sorted(report.counters.items()):
        table.add_row(key, str(value))
    add_stop_row(table, report.stop_reason, STARTS_OVER if report.dry_run else FROM_THE_START)
    console.print(table)
