import logging
from typing import Annotated

from typer import Context, Option, Typer

from uyemanager.cli.callbacks import (
    meta as meta_callbacks,
)
from uyemanager.cli.commands import (
    auth_app,
    backfill_app,
    bandcamp_app,
    catalog_app,
    completion_app,
    db_app,
    discogs_app,
    library_app,
    scrape_app,
    search_app,
    serve,
    show_app,
    task_app,
    worker,
)
from uyemanager.utils.console import (
    get_console,
)
from uyemanager.utils.log import (
    show_http_logs,
)
from uyemanager.utils.output import (
    OutputFormat,
)

app = Typer(help="Collect music catalogs from Spotify, Discogs and Bandcamp into Postgres.")
app.add_typer(scrape_app, name="scrape")
app.add_typer(library_app, name="library")
app.add_typer(auth_app, name="auth")
app.add_typer(search_app, name="search")
app.add_typer(show_app, name="show")
app.add_typer(task_app, name="task")
app.command("worker")(worker)
app.command("serve")(serve)
app.add_typer(db_app, name="db")
app.add_typer(discogs_app, name="discogs")
app.add_typer(bandcamp_app, name="bandcamp")
app.add_typer(catalog_app, name="catalog")
app.add_typer(backfill_app, name="backfill")
app.add_typer(completion_app, name="completion")

console = get_console()


@app.callback()
def main(
    ctx: Context,
    version: Annotated[  # noqa: ARG001
        bool,
        Option(
            "--version",
            "-v",
            help="Show the application's version and exit.",
            callback=meta_callbacks.version_cb,
            is_eager=True,
        ),
    ] = False,
    authors: Annotated[  # noqa: ARG001
        bool,
        Option(
            "--authors",
            "-A",
            help="Show the application's authors contacts and exit.",
            callback=meta_callbacks.authors_cb,
            is_eager=True,
        ),
    ] = False,
    verbose: Annotated[
        bool,
        Option(
            "--verbose",
            "-V",
            help="Enable verbose (DEBUG) logging.",
        ),
    ] = False,
    output_format: Annotated[
        OutputFormat,
        Option(
            "--output-format",
            "-f",
            help="Output format.",
        ),
    ] = OutputFormat.text,
) -> None:
    """Manage the main application state and top-level options like --version."""
    ctx.ensure_object(dict)
    ctx.obj["output_format"] = output_format
    if verbose:
        root = logging.getLogger()
        root.setLevel(logging.DEBUG)
        for handler in root.handlers:
            handler.setLevel(logging.DEBUG)
        show_http_logs(shown=True)
