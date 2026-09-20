from datetime import timedelta
from typing import Annotated

import structlog
import typer
from rich.table import Table
from typer import Argument, Context, Option, Typer

from spotify_scraper.application.deepen import (
    DEFAULT_STALE_AFTER,
    DeepenReport,
    DeepenRequest,
    DeepenSource,
    DeepenUseCase,
    kinds_for,
)
from spotify_scraper.application.queries import REQUESTS_PER_ARTIST, LibraryStatusUseCase
from spotify_scraper.application.scan_library import (
    OWNED_ONLY_SCOPE,
    LibrarySource,
    ScanLibraryUseCase,
    ScanReport,
    ScanRequest,
)
from spotify_scraper.application.scrape_artist import ScrapeArtistUseCase
from spotify_scraper.application.stop import RunLimits, StopReason
from spotify_scraper.cli.progress import RichProgressReporter
from spotify_scraper.cli.runner import resolve_format, run_with_context
from spotify_scraper.core.container import AppContext, AuthMode
from spotify_scraper.domain.models import DeepScope, LibraryStatus, TaskStatus
from spotify_scraper.infrastructure.spotify.refs import parse_playlist_ref
from spotify_scraper.utils.console import get_console
from spotify_scraper.utils.output import render_output

app = Typer(help="Read your own Spotify account: library sources and playlists.")
console = get_console()
log = structlog.get_logger(__name__)

MaxRequests = Annotated[
    int | None,
    Option("--max-requests", min=1, help="Stop once this run has spent that many requests."),
]


@app.command("followed")
def followed(ctx: Context, max_requests: MaxRequests = None) -> None:
    """Scrape the artists you follow."""
    _run(ctx, ScanRequest(source=LibrarySource.followed_artists), max_requests=max_requests)


@app.command("saved-tracks")
def saved_tracks(ctx: Context, max_requests: MaxRequests = None) -> None:
    """Scrape your Liked Songs, with the albums and artists behind them."""
    _run(ctx, ScanRequest(source=LibrarySource.saved_tracks), max_requests=max_requests)


@app.command("saved-albums")
def saved_albums(ctx: Context, max_requests: MaxRequests = None) -> None:
    """Scrape your saved albums, including the tracks on them."""
    _run(ctx, ScanRequest(source=LibrarySource.saved_albums), max_requests=max_requests)


@app.command("playlists")
def playlists(
    ctx: Context,
    owned_only: Annotated[
        bool,
        Option("--owned-only", help="Skip playlists you follow but did not create."),
    ] = False,
    force: Annotated[
        bool,
        Option("--force", help="Re-read playlists even when their snapshot is unchanged."),
    ] = False,
    max_playlists: Annotated[
        int | None,
        Option("--max-playlists", min=1, help="Stop after this many playlists this run."),
    ] = None,
    max_requests: MaxRequests = None,
) -> None:
    """Scrape your playlists and everything in them.

    Unchanged playlists are skipped, so re-running after an interrupted sweep continues
    where it stopped rather than paying for the whole library again.
    """
    _run(
        ctx,
        ScanRequest(source=LibrarySource.my_playlists, owned_only=owned_only, force=force),
        max_units=max_playlists,
        max_requests=max_requests,
    )


@app.command("playlist")
def playlist(
    ctx: Context,
    reference: Annotated[str, Argument(help="Playlist ID, URI or open.spotify.com URL.")],
) -> None:
    """Scrape one playlist. Works for other people's playlists too."""
    _run(ctx, ScanRequest(source=LibrarySource.playlist, target=parse_playlist_ref(reference)))


@app.command("deepen")
def deepen(
    ctx: Context,
    sources: Annotated[
        list[DeepenSource] | None,
        Option("--from", help="Where the artists were seen. Repeatable."),
    ] = None,
    scope: Annotated[
        DeepScope,
        Option("--artists", help="Only the act a release is credited to, or every credit."),
    ] = DeepScope.primary,
    stale_after: Annotated[
        int,
        Option("--stale-after", min=0, help="Days before a fetched artist is worth redoing."),
    ] = DEFAULT_STALE_AFTER.days,
    max_artists: Annotated[
        int | None,
        Option("--max-artists", min=1, help="Stop after this many artists this run."),
    ] = None,
    max_requests: MaxRequests = None,
    dry_run: Annotated[
        bool,
        Option("--dry-run", help="Report how many artists are owed, without scraping."),
    ] = False,
) -> None:
    """Walk the full catalogue of artists your library already pointed at.

    This is the slow half of a sweep — tens of thousands of requests for a large library —
    so it runs on its own and in slices. Artists fetched within ``--stale-after`` are
    skipped, which is what makes repeated runs pick up where the last one stopped.
    """
    fmt = resolve_format(ctx)
    chosen = sources or [DeepenSource.all]

    async def handler(context: AppContext) -> DeepenReport:
        request = DeepenRequest(
            sources=kinds_for(chosen),
            scope=scope,
            stale_after=timedelta(days=stale_after),
            market=context.settings.scrape.market,
            include_groups=context.settings.scrape.album_groups,
            fetch_tracks=context.settings.scrape.fetch_tracks,
            fetch_full_tracks=context.settings.scrape.fetch_full_tracks,
            store_raw_payloads=context.settings.scrape.store_raw_payloads,
            dry_run=dry_run,
        )
        with RichProgressReporter(console, "Artists") as progress:
            use_case = DeepenUseCase(
                ScrapeArtistUseCase(context.gateway, context.uow_factory),
                context.uow_factory,
                stop=context.stop,
                progress=progress,
            )
            return await use_case.execute(request)

    report = run_with_context(
        handler,
        auth=AuthMode.user,
        scopes=[],
        limits=RunLimits(max_units=max_artists, max_requests=max_requests),
    )
    render_output(report.as_dict(), fmt, text_render=lambda: _render_deepen(report))
    if report.status is TaskStatus.failed:
        raise typer.Exit(1)


@app.command("status")
def status(
    ctx: Context,
    stale_after: Annotated[
        int,
        Option("--stale-after", min=0, help="Days before a fetched artist counts as owed."),
    ] = DEFAULT_STALE_AFTER.days,
) -> None:
    """Report what is stored and what a sweep still owes. Reads only the database."""
    fmt = resolve_format(ctx)

    async def handler(context: AppContext) -> LibraryStatus:
        return await LibraryStatusUseCase(context.uow_factory).execute(timedelta(days=stale_after))

    view = run_with_context(handler)
    render_output(_status_dict(view), fmt, text_render=lambda: _render_status(view, stale_after))


def _run(
    ctx: Context,
    request: ScanRequest,
    *,
    max_units: int | None = None,
    max_requests: int | None = None,
) -> None:
    fmt = resolve_format(ctx)
    scopes = list(request.source.scopes)
    if request.owned_only:
        scopes.append(OWNED_ONLY_SCOPE)

    async def handler(context: AppContext) -> ScanReport:
        scoped = ScanRequest(
            source=request.source,
            target=request.target,
            owned_only=request.owned_only,
            force=request.force,
            market=context.settings.scrape.market,
            store_raw_payloads=context.settings.scrape.store_raw_payloads,
            fetch_album_tracks=context.settings.scrape.fetch_tracks,
        )
        with RichProgressReporter(console, "Items") as progress:
            use_case = ScanLibraryUseCase(
                context.library,
                context.uow_factory,
                catalog=context.gateway,
                stop=context.stop,
                progress=progress,
            )
            return await use_case.execute(scoped)

    report = run_with_context(
        handler,
        auth=AuthMode.user,
        scopes=scopes,
        limits=RunLimits(max_units=max_units, max_requests=max_requests),
    )
    render_output(report.as_dict(), fmt, text_render=lambda: _render(report))
    if report.status is TaskStatus.failed:
        raise typer.Exit(1)


def _render(report: ScanReport) -> None:
    table = Table(title=f"{report.source.value} — {report.status.value}", show_header=False)
    table.add_row("task id", str(report.task_id))
    for key, value in sorted(report.counters.items()):
        table.add_row(key, str(value))
    _add_stop_row(table, report.stop_reason)
    if report.error:
        table.add_row("error", f"[danger]{report.error}[/danger]")
    console.print(table)


def _render_deepen(report: DeepenReport) -> None:
    title = "deepen — dry run" if report.dry_run else f"deepen — {report.status.value}"
    table = Table(title=title, show_header=False)
    table.add_row("task id", str(report.task_id))
    table.add_row("artists owed", str(report.candidates))
    table.add_row("estimated requests", f"~{report.candidates * REQUESTS_PER_ARTIST}")
    for key, value in sorted(report.counters.items()):
        table.add_row(key, str(value))
    _add_stop_row(table, report.stop_reason)
    if report.error:
        table.add_row("error", f"[danger]{report.error}[/danger]")
    console.print(table)


def _add_stop_row(table: Table, reason: StopReason | None) -> None:
    if reason is not None:
        table.add_row("stopped", f"[warning]{reason.value} — {reason.hint}[/warning]")


def _render_status(view: LibraryStatus, stale_after: int) -> None:
    table = Table(title="library", show_header=False)
    table.add_row(
        "playlists",
        f"{view.playlists} total · {view.playlists_fresh} fresh · {view.playlists_stale} stale",
    )
    table.add_row("playlist tracks", str(view.playlist_tracks))
    table.add_row(
        "artists",
        f"{view.artists} total · {view.artists_fetched} fetched · "
        f"{view.artists_never_fetched} never fetched",
    )
    table.add_row("albums", str(view.albums))
    table.add_row("tracks", str(view.tracks))
    table.add_row(
        f"deepen owed (stale-after {stale_after}d)",
        f"{view.deepen_remaining} artists ≈ {view.deepen_remaining * REQUESTS_PER_ARTIST} requests",
    )
    console.print(table)


def _status_dict(view: LibraryStatus) -> dict[str, object]:
    return {
        "playlists": view.playlists,
        "playlists_fresh": view.playlists_fresh,
        "playlists_stale": view.playlists_stale,
        "playlist_tracks": view.playlist_tracks,
        "artists": view.artists,
        "artists_fetched": view.artists_fetched,
        "artists_never_fetched": view.artists_never_fetched,
        "albums": view.albums,
        "tracks": view.tracks,
        "deepen_remaining": view.deepen_remaining,
    }
