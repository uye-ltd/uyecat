from datetime import timedelta
from typing import Annotated

import structlog
import typer
from typer import Argument, Context, Option, Typer

from uyecat.app.deepen import (
    DEFAULT_STALE_AFTER,
    DeepenReport,
    DeepenRequest,
    DeepenSource,
    DeepenUseCase,
    kinds_for,
)
from uyecat.app.queries import (
    LibraryStatusUseCase,
    LibraryView,
)
from uyecat.app.scan_library import (
    OWNED_ONLY_SCOPE,
    LibrarySource,
    ScanLibraryUseCase,
    ScanReport,
    ScanRequest,
)
from uyecat.app.scrape_artist import ScrapeArtistUseCase
from uyecat.app.stop import RunLimits
from uyecat.cli.presentation.library import render, render_deepen, render_status
from uyecat.cli.progress import progress_for
from uyecat.cli.runner import resolve_format, run_with_context
from uyecat.core.container import AppContext, AuthMode
from uyecat.core.settings import parse_album_groups
from uyecat.domain.models import DeepScope, LibraryStatus, TaskStatus
from uyecat.infra.spotify.refs import parse_playlist_ref
from uyecat.utils.console import get_console
from uyecat.utils.output import render_output

app = Typer(help="Read your own Spotify account: library sources and playlists.")
console = get_console()
log = structlog.get_logger(__name__)

SECONDS_PER_MINUTE = 60
MINUTES_PER_HOUR = 60

MaxRequests = Annotated[
    int | None,
    Option("--max-requests", min=1, help="Stop once this run has spent that many requests."),
]


@app.command("followed")
def followed(ctx: Context, max_requests: MaxRequests = None) -> None:
    """Scrape the artists you follow. Always reads the list from the start."""
    _run(ctx, ScanRequest(source=LibrarySource.followed_artists), max_requests=max_requests)


@app.command("saved-tracks")
def saved_tracks(ctx: Context, max_requests: MaxRequests = None) -> None:
    """Scrape your Liked Songs, with the albums and artists behind them.

    Always reads the list from the start, so a run cut short is not continued by the next.
    """
    _run(ctx, ScanRequest(source=LibrarySource.saved_tracks), max_requests=max_requests)


@app.command("saved-albums")
def saved_albums(ctx: Context, max_requests: MaxRequests = None) -> None:
    """Scrape your saved albums, including the tracks on them.

    Always reads the list from the start, so a run cut short is not continued by the next.
    """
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
    include_groups: Annotated[
        str | None,
        Option("--include-groups", "-g", help="Release groups to walk. `appears_on` is 75%."),
    ] = None,
    full_tracks: Annotated[
        bool,
        Option("--full-tracks/--no-full-tracks", help="Also fetch each track for its ISRC."),
    ] = False,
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

    This is the slow half of a sweep, so its defaults are the cheap ones. Unlike
    `scrape artist` it does **not** fetch each track individually: that buys only ISRC and
    popularity, and at this scale it is the difference between thousands of requests and
    millions. Pass --full-tracks when ISRC matters, and narrow --include-groups: three
    quarters of an average artist's releases are `appears_on`, other people's records.
    """
    fmt = resolve_format(ctx)
    chosen = sources or [DeepenSource.all]

    async def handler(context: AppContext) -> DeepenReport:
        request = DeepenRequest(
            sources=kinds_for(chosen),
            scope=scope,
            stale_after=timedelta(days=stale_after),
            market=context.settings.scrape.market,
            include_groups=(
                parse_album_groups(include_groups)
                if include_groups
                else context.settings.scrape.album_groups
            ),
            fetch_tracks=context.settings.scrape.fetch_tracks,
            fetch_full_tracks=full_tracks and context.settings.scrape.fetch_full_tracks,
            store_raw_payloads=context.settings.scrape.store_raw_payloads,
            dry_run=dry_run,
        )
        with progress_for(fmt, console, "Artists") as progress:
            use_case = DeepenUseCase(
                ScrapeArtistUseCase(
                    context.gateway, context.uow_factory, parse_reference=context.parse_reference
                ),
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
    render_output(report.as_dict(), fmt, text_render=lambda: render_deepen(report))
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

    async def handler(context: AppContext) -> LibraryView:
        return await LibraryStatusUseCase(context.uow_factory).execute(timedelta(days=stale_after))

    view = run_with_context(handler)
    render_output(_status_dict(view), fmt, text_render=lambda: render_status(view, stale_after))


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
        with progress_for(fmt, console, "Items") as progress:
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
    render_output(report.as_dict(), fmt, text_render=lambda: render(report))
    if report.status is TaskStatus.failed:
        raise typer.Exit(1)


def _status_dict(view: LibraryView) -> dict[str, object]:
    return {"quota": view.quota.as_dict(), **_counts_dict(view.status)}


def _counts_dict(view: LibraryStatus) -> dict[str, object]:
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
