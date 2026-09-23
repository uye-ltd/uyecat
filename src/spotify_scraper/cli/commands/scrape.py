from typing import Annotated

import structlog
import typer
from rich.table import Table
from typer import Argument, Context, Option, Typer

from spotify_scraper.application.albums import DEFAULT_ALBUM_BATCH as ALBUM_BATCH
from spotify_scraper.application.dto import ScrapeReport, ScrapeRequest
from spotify_scraper.application.scrape_artist import ScrapeArtistUseCase
from spotify_scraper.application.scrape_label import (
    LabelReport,
    LabelRequest,
    ScrapeLabelUseCase,
)
from spotify_scraper.application.stop import RunLimits
from spotify_scraper.cli.progress import progress_for
from spotify_scraper.cli.runner import resolve_format, run_with_context
from spotify_scraper.core.container import AppContext
from spotify_scraper.core.settings import parse_album_groups
from spotify_scraper.domain.models import TaskStatus
from spotify_scraper.infrastructure.spotify.errors import SpotifyUndocumentedError
from spotify_scraper.infrastructure.spotify.labels import UNDOCUMENTED_LABEL_FILTER
from spotify_scraper.infrastructure.spotify.pagination import SAFE_PAGE_LIMIT as SEARCH_PAGE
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
                parse_album_groups(include_groups) if include_groups else scrape.album_groups
            ),
            fetch_tracks=scrape.fetch_tracks and not no_tracks,
            fetch_full_tracks=scrape.fetch_full_tracks and not no_full_tracks,
            store_raw_payloads=scrape.store_raw_payloads,
            dry_run=dry_run,
        )
        with progress_for(fmt, console, "Releases") as progress:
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


@app.command("label")
def scrape_label(
    ctx: Context,
    label: Annotated[str, Argument(help="Label name as it appears on releases.")],
    exact: Annotated[
        bool,
        Option("--exact", help="Require the label to match byte for byte."),
    ] = False,
    years: Annotated[
        str | None,
        Option("--year", "-y", help="Restrict to a year or span, e.g. 1990-1999."),
    ] = None,
    market: Annotated[
        str | None,
        Option("--market", "-m", help="ISO 3166-1 alpha-2 market. Overrides the configured one."),
    ] = None,
    no_tracks: Annotated[
        bool,
        Option("--no-tracks", help="Stop at releases; do not walk their track lists."),
    ] = False,
    no_full_tracks: Annotated[
        bool,
        Option("--no-full-tracks", help="Skip the per-track fetch that supplies ISRC."),
    ] = False,
    max_albums: Annotated[
        int | None,
        Option("--max-albums", min=1, help="Stop after this many candidates this run."),
    ] = None,
    max_requests: Annotated[
        int | None,
        Option("--max-requests", min=1, help="Stop once this run has spent that many requests."),
    ] = None,
    dry_run: Annotated[
        bool,
        Option("--dry-run", help="Count candidates from search without fetching them."),
    ] = False,
) -> None:
    """Scrape a label's albums, confirming each one against its own `label` field.

    Spotify has no label entity, so this searches for candidates and then checks them. The
    search filter it relies on is absent from the OpenAPI schema, which is why it needs
    SPOTIFY_SCRAPER_ALLOW_UNDOCUMENTED=true. Results are what Spotify returns and confirms,
    not a guaranteed complete catalogue — see docs/spotify_api.md.
    """
    fmt = resolve_format(ctx)

    async def handler(context: AppContext) -> LabelReport:
        # Refuse before a task row exists: a configuration choice is not a failed scrape.
        # The gateway guards this too; here it is caught early enough to leave no trace.
        if not context.settings.api.allow_undocumented:
            raise SpotifyUndocumentedError(UNDOCUMENTED_LABEL_FILTER)
        scrape = context.settings.scrape
        request = LabelRequest(
            label=label,
            exact=exact,
            years=_parse_years(years),
            market=market or scrape.market,
            fetch_tracks=not no_tracks and scrape.fetch_tracks,
            fetch_full_tracks=not no_full_tracks and scrape.fetch_full_tracks,
            store_raw_payloads=scrape.store_raw_payloads,
            dry_run=dry_run,
        )
        with progress_for(fmt, console, "Candidates") as progress:
            use_case = ScrapeLabelUseCase(
                context.gateway,
                context.uow_factory,
                stop=context.stop,
                progress=progress,
            )
            return await use_case.execute(request)

    report = run_with_context(
        handler, limits=RunLimits(max_units=max_albums, max_requests=max_requests)
    )
    render_output(report.as_dict(), fmt, text_render=lambda: _render_label(report))
    if report.status is TaskStatus.failed:
        raise typer.Exit(1)


def _parse_years(raw: str | None) -> tuple[int, int] | None:
    """Read `1994` or `1990-1999`; anything else is a usage error."""
    if not raw:
        return None
    start, dash, end = raw.partition("-")
    if dash and not end:
        raise typer.BadParameter(f"{raw!r} is a span with no end year")
    try:
        years = (int(start), int(end or start))
    except ValueError as exc:
        raise typer.BadParameter(f"{raw!r} is not a year or a year span") from exc
    if years[0] > years[1]:
        raise typer.BadParameter(f"{raw!r} ends before it starts")
    return years


def _render_label(report: LabelReport) -> None:
    title = f"{report.label} — " + ("dry run" if report.dry_run else report.status.value)
    table = Table(title=title, show_header=False)
    table.add_row("task id", str(report.task_id))
    table.add_row("candidates", str(report.candidates))
    if report.dry_run:
        table.add_row("estimated requests", f"~{_estimate(report.candidates)}")
    for key, value in sorted(report.counters.items()):
        table.add_row(key, str(value))
    if report.truncated:
        table.add_row(
            "truncated",
            "[warning]more hits than search can page through; narrow with --year[/warning]",
        )
    if report.stop_reason:
        table.add_row(
            "stopped",
            f"[warning]{report.stop_reason.value} — {report.stop_reason.hint}[/warning]",
        )
    if report.error:
        table.add_row("error", f"[danger]{report.error}[/danger]")
    console.print(table)


def _estimate(candidates: int) -> int:
    """Roughly: a search page per 10 hits, an album batch per 20, a track page each."""
    return candidates // SEARCH_PAGE + candidates // ALBUM_BATCH + candidates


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
