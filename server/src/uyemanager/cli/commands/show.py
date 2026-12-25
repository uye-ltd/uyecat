from typing import Annotated

from typer import Argument, Context, Option, Typer

from uyemanager.app.queries import (
    ArtistView,
    ShowArtistUseCase,
    StatsUseCase,
    StatsView,
)
from uyemanager.cli.presentation.show import (
    render_artist,
    render_stats,
    task_payload,
)
from uyemanager.cli.runner import (
    resolve_format,
    run_with_context,
)
from uyemanager.core.container import (
    AppContext,
)
from uyemanager.utils.console import (
    get_console,
)
from uyemanager.utils.output import (
    render_output,
)

app = Typer(help="Inspect what the local database already holds.")
console = get_console()

DASH = "—"


@app.command("artist")
def show_artist(
    ctx: Context,
    reference: Annotated[str, Argument(help="Spotify artist ID, URI, URL, or stored name.")],
) -> None:
    """Print a stored artist with its releases and the tasks that found it."""
    fmt = resolve_format(ctx)

    async def handler(context: AppContext) -> ArtistView:
        return await ShowArtistUseCase(
            context.uow_factory, parse_reference=context.parse_reference
        ).execute(reference)

    view = run_with_context(handler)
    payload = {
        "artist": {
            "id": view.artist.id,
            "spotify_id": view.artist.source_id.value,
            "name": view.artist.name,
            "popularity": view.artist.popularity,
            "followers_total": view.artist.followers_total,
            "genres": list(view.artist.genres),
        },
        "releases": [
            {
                "album_id": release.album_id,
                "spotify_id": release.album_source_id,
                "name": release.name,
                "album_type": release.album_type.value,
                "album_group": release.album_group.value,
                "release_date": release.release_date.isoformat() if release.release_date else None,
                "total_tracks": release.total_tracks,
                "tracks_stored": release.tracks_stored,
            }
            for release in view.releases
        ],
        "tasks": [task_payload(task) for task in view.tasks],
    }
    render_output(payload, fmt, text_render=lambda: render_artist(view))


@app.command("stats")
def show_stats(
    ctx: Context,
    tasks: Annotated[int, Option("--tasks", "-t", min=0, help="Recent tasks to list.")] = 5,
) -> None:
    """Print row counts per table and the most recent scrape tasks."""
    fmt = resolve_format(ctx)

    async def handler(context: AppContext) -> StatsView:
        return await StatsUseCase(context.uow_factory).execute(tasks)

    view = run_with_context(handler)
    payload = {
        "counts": view.counts,
        "recent_tasks": [task_payload(task) for task in view.recent_tasks],
    }
    render_output(payload, fmt, text_render=lambda: render_stats(view))
