from typing import Annotated

import structlog
import typer
from rich.table import Table
from typer import Argument, Context, Option, Typer

from spotify_scraper.application.dto import ScrapeReport, ScrapeRequest
from spotify_scraper.application.scrape_artist import ScrapeArtistUseCase
from spotify_scraper.cli.progress import RichProgressReporter
from spotify_scraper.cli.runner import resolve_format, run_with_context
from spotify_scraper.core.container import AppContext
from spotify_scraper.core.settings import DEFAULT_ALBUM_GROUPS
from spotify_scraper.domain.models import AlbumGroup, TaskStatus
from spotify_scraper.utils.console import get_console
from spotify_scraper.utils.output import render_output

app = Typer(help="Pull catalog data from Spotify into Postgres.")
console = get_console()
log = structlog.get_logger(__name__)


@app.command("artist")
def scrape_artist(
    ctx: Context,
    reference: Annotated[
        str,
        Argument(help="Spotify artist ID, URI, open.spotify.com URL, or artist name."),
    ],
    market: Annotated[
        str | None,
        Option("--market", "-m", help="ISO 3166-1 alpha-2 market. Overrides the configured one."),
    ] = None,
    include_groups: Annotated[
        str | None,
        Option("--include-groups", "-g", help="Comma-separated release groups to walk."),
    ] = None,
    no_tracks: Annotated[
        bool,
        Option("--no-tracks", help="Stop at releases; do not walk their track lists."),
    ] = False,
    no_full_tracks: Annotated[
        bool,
        Option("--no-full-tracks", help="Skip the per-track fetch that supplies ISRC."),
    ] = False,
    dry_run: Annotated[
        bool,
        Option("--dry-run", help="Resolve the artist and count releases without writing."),
    ] = False,
) -> None:
    """Scrape one artist: releases, tracks and credited collaborators."""
    fmt = resolve_format(ctx)

    async def handler(context: AppContext) -> ScrapeReport:
        scrape = context.settings.scrape
        request = ScrapeRequest(
            reference=reference,
            market=market or scrape.market,
            include_groups=(
                _parse_groups(include_groups) if include_groups else scrape.album_groups
            ),
            fetch_tracks=scrape.fetch_tracks and not no_tracks,
            fetch_full_tracks=scrape.fetch_full_tracks and not no_full_tracks,
            store_raw_payloads=scrape.store_raw_payloads,
            dry_run=dry_run,
        )
        with RichProgressReporter(console, "Releases") as progress:
            use_case = ScrapeArtistUseCase(
                context.gateway,
                context.uow_factory,
                progress=progress,
            )
            return await use_case.execute(request)

    report = run_with_context(handler)
    render_output(report.as_dict(), fmt, text_render=lambda: _render_report(report))
    if report.status is TaskStatus.failed:
        raise typer.Exit(1)


def _parse_groups(raw: str) -> tuple[AlbumGroup, ...]:
    groups = tuple(AlbumGroup(part.strip()) for part in raw.split(",") if part.strip())
    return groups or DEFAULT_ALBUM_GROUPS


def _render_report(report: ScrapeReport) -> None:
    title = f"{report.artist.name} ({report.artist.source_id.value})"
    table = Table(title=title, show_header=False)
    table.add_row(
        "status", report.status.value + (" [dim](dry run)[/dim]" if report.dry_run else "")
    )
    table.add_row("task id", str(report.task_id))
    for key, value in sorted(report.counters.items()):
        table.add_row(key, str(value))
    if report.error:
        table.add_row("error", f"[danger]{report.error}[/danger]")
    console.print(table)
