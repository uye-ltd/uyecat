from typing import Annotated

from rich.markup import escape
from rich.table import Table
from typer import Argument, Context, Option, Typer

from uyecat.domain.models import (
    Artist,
)
from uyemanager.app.queries import (
    SearchArtistsUseCase,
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

app = Typer(help="Query the Spotify catalog without writing to the database.")
console = get_console()


@app.command("artist")
def search_artist(
    ctx: Context,
    query: Annotated[str, Argument(help="Free-text artist name.")],
    limit: Annotated[
        int | None,
        Option("--limit", "-n", min=1, max=50, help="Maximum results to return."),
    ] = None,
) -> None:
    """Search Spotify for artists and print the matching IDs."""
    fmt = resolve_format(ctx)

    async def handler(context: AppContext) -> list[Artist]:
        use_case = SearchArtistsUseCase(context.gateway)
        return await use_case.execute(query, limit or context.settings.scrape.search_limit)

    artists = run_with_context(handler)
    payload = [_as_dict(artist) for artist in artists]
    render_output(payload, fmt, text_render=lambda: _render(artists))


def _as_dict(artist: Artist) -> dict[str, object]:
    return {
        "id": artist.source_id.value,
        "source": artist.source_id.source.value,
        "name": artist.name,
        "popularity": artist.popularity,
        "followers_total": artist.followers_total,
        "genres": list(artist.genres),
        "external_url": artist.source_id.external_url,
    }


def _render(artists: list[Artist]) -> None:
    if not artists:
        console.print("[warning]No matches.[/warning]")
        return
    table = Table(title="Spotify artists")
    table.add_column("id")
    table.add_column("name")
    table.add_column("popularity", justify="right")
    table.add_column("followers", justify="right")
    table.add_column("genres")
    for artist in artists:
        table.add_row(
            artist.source_id.value,
            escape(artist.name),
            _blank(artist.popularity),
            _blank(artist.followers_total),
            escape(", ".join(artist.genres)),
        )
    console.print(table)


def _blank(value: int | None) -> str:
    return "—" if value is None else str(value)
