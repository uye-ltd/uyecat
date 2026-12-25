from datetime import timedelta
from typing import Annotated

import structlog
import typer
from typer import Argument, Context, Option, Typer

from uyecat.app.scan_library import (
    OWNED_ONLY_SCOPE,
    LibrarySource,
    ScanLibraryUseCase,
    ScanReport,
    ScanRequest,
)
from uyecat.app.scrape_artist import (
    ScrapeArtistUseCase,
)
from uyecat.app.stop import (
    RunLimits,
)
from uyecat.domain.models import (
    DeepScope,
    LibraryStatus,
    TaskStatus,
)
from uyecat.infra.spotify.refs import (
    parse_playlist_ref,
)
from uyemanager.app.deepen import (
    DEFAULT_STALE_AFTER,
    DeepenReport,
    DeepenRequest,
    DeepenSource,
    DeepenUseCase,
    kinds_for,
)
from uyemanager.app.library_status import (
    LibraryStatusUseCase,
    LibraryView,
)
from uyemanager.cli.callbacks.release_groups import (
    release_groups_cb,
)
from uyemanager.cli.presentation.library import (
    render,
    render_deepen,
    render_status,
)
from uyemanager.cli.progress import (
    progress_for,
)
from uyemanager.cli.runner import (
    resolve_format,
    run_with_context,
)
from uyemanager.core.container import (
    AppContext,
    AuthMode,
)
from uyemanager.core.settings import (
    ScrapeSettings,
    parse_album_groups,
)
from uyemanager.utils.output import (
    render_output,
)

app = Typer(help="Read your own Spotify account: library sources and playlists.")
log = structlog.get_logger(__name__)

MaxRequests = Annotated[
    int | None,
    Option("--max-requests", min=1, help="Stop once this run has spent that many requests."),
]

DeepenSources = Annotated[
    list[DeepenSource] | None,
    Option("--from", help="Where the artists were seen. Repeatable."),
]
DeepenArtists = Annotated[
    DeepScope,
    Option("--artists", help="Only the act a release is credited to, or every credit."),
]
StaleAfter = Annotated[
    int,
    Option(
        "--stale-after", min=0, help="Days before a fetched artist is worth redoing; 0 for all."
    ),
]
IncludeGroups = Annotated[
    str | None,
    Option(
        "--include-groups",
        "-g",
        callback=release_groups_cb,
        help="Comma-separated release groups to walk: album, single, compilation, appears_on. "
        "The last is 75% of an average artist.",
    ),
]
FullTracks = Annotated[
    bool,
    Option("--full-tracks/--no-full-tracks", help="Also fetch each track for its ISRC."),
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
    where it stopped rather than paying for the whole library again. With --force it starts
    over; `task resume` continues it.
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
    sources: DeepenSources = None,
    scope: DeepenArtists = DeepScope.primary,
    stale_after: StaleAfter = DEFAULT_STALE_AFTER.days,
    include_groups: IncludeGroups = None,
    full_tracks: FullTracks = False,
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

    Those are the artists seen by a library sweep or by your own `scrape artist`. Artists met
    while deepening somebody else are stored but not deepened, so repeated runs come to an end.
    To walk one of them, run `scrape artist`.

    This is the slow half of a sweep, so its defaults are the cheap ones. Unlike
    `scrape artist` it does **not** fetch each track individually: that buys only ISRC and
    popularity, and at this scale it is the difference between thousands of requests and
    millions. Pass --full-tracks when ISRC matters, and narrow --include-groups: three
    quarters of an average artist's releases are `appears_on`, other people's records.
    """
    fmt = resolve_format(ctx)

    async def handler(context: AppContext) -> DeepenReport:
        request = _deepen_request(
            context.settings.scrape,
            sources=sources,
            scope=scope,
            stale_after=stale_after,
            include_groups=include_groups,
            full_tracks=full_tracks,
            dry_run=dry_run,
        )
        with progress_for(fmt, "Artists") as progress:
            use_case = DeepenUseCase(
                ScrapeArtistUseCase(
                    context.gateway,
                    context.uow_factory,
                    parse_reference=context.parse_reference,
                    stop=context.stop,
                ),
                context.uow_factory,
                stop=context.stop,
                progress=progress,
                rates=context.read_rates,
            )
            return await use_case.execute(request)

    report = run_with_context(
        handler,
        # A dry run asks only the database.
        auth=AuthMode.app if dry_run else AuthMode.user,
        limits=RunLimits(max_units=max_artists, max_requests=max_requests),
    )
    render_output(report.as_dict(), fmt, text_render=lambda: render_deepen(report))
    if report.status is TaskStatus.failed:
        raise typer.Exit(1)


@app.command("status")
def status(
    ctx: Context,
    sources: DeepenSources = None,
    scope: DeepenArtists = DeepScope.primary,
    stale_after: StaleAfter = DEFAULT_STALE_AFTER.days,
    include_groups: IncludeGroups = None,
    full_tracks: FullTracks = False,
) -> None:
    """Report what is stored and what `deepen` still owes. Reads only the database.

    An artist is owed until walked with the options asked for, so pass the ones you give
    `library deepen`: an artist walked for albums alone is still owed its singles.
    """
    fmt = resolve_format(ctx)

    async def handler(context: AppContext) -> LibraryView:
        request = _deepen_request(
            context.settings.scrape,
            sources=sources,
            scope=scope,
            stale_after=stale_after,
            include_groups=include_groups,
            full_tracks=full_tracks,
        )
        use_case = LibraryStatusUseCase(context.uow_factory, rates=context.read_rates)
        return await use_case.execute(request)

    view = run_with_context(handler)
    render_output(_status_dict(view), fmt, text_render=lambda: render_status(view, stale_after))


def _deepen_request(
    scrape: ScrapeSettings,
    *,
    sources: list[DeepenSource] | None,
    scope: DeepScope,
    stale_after: int,
    include_groups: str | None,
    full_tracks: bool,
    dry_run: bool = False,
) -> DeepenRequest:
    return DeepenRequest(
        sources=kinds_for(sources or [DeepenSource.all]),
        scope=scope,
        stale_after=timedelta(days=stale_after),
        market=scrape.market,
        include_groups=(
            parse_album_groups(include_groups) if include_groups else scrape.album_groups
        ),
        fetch_tracks=scrape.fetch_tracks,
        fetch_full_tracks=full_tracks,
        store_raw_payloads=scrape.store_raw_payloads,
        dry_run=dry_run,
    )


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
        with progress_for(fmt, "Items") as progress:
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
    return {
        "quota": view.quota.as_dict(),
        **_counts_dict(view.status),
        "deepen_remaining": view.cost.artists,
        "deepen_estimated_requests": view.cost.requests,
    }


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
    }
