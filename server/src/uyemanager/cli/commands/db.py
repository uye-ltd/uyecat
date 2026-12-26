from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

import structlog
import typer
from alembic import command
from alembic.config import Config
from alembic.util import CommandError
from rich.markup import escape
from typer import Argument, Option, Typer

from uyecat.domain.errors import (
    ScraperError,
)
from uyemanager.cli.runner import (
    run_with_context,
)
from uyemanager.utils.console import (
    get_console,
    get_error_console,
)
from uyemanager.utils.misc import (
    find_project_root,
)

app = Typer(help="Manage the database schema.")
console = get_console()
log = structlog.get_logger(__name__)


def alembic_config() -> Config:
    """Locate ``alembic.ini`` next to the project root."""
    ini_path = find_project_root() / "alembic.ini"
    if not ini_path.is_file():
        message = f"alembic.ini not found at {ini_path}"
        raise typer.BadParameter(message)
    config = Config(str(ini_path))
    config.set_main_option("script_location", str(Path(ini_path.parent, "migrations")))
    return config


@contextmanager
def _reported() -> Iterator[None]:
    """Show what Alembic or the connection says is wrong as one message and exit 1."""
    try:
        yield
    except (CommandError, ScraperError) as exc:
        get_error_console().print(f"[danger]{escape(str(exc))}[/danger]")
        raise typer.Exit(1) from exc


@app.command("upgrade")
def upgrade(
    revision: Annotated[str, Option("--revision", "-r", help="Target revision.")] = "head",
) -> None:
    """Apply migrations up to *revision*."""
    with _reported():
        command.upgrade(alembic_config(), revision)


@app.command("downgrade")
def downgrade(
    revision: Annotated[
        str, Argument(help="Target revision, e.g. base. Relative steps need a separator: -- -1.")
    ],
) -> None:
    """Roll migrations back to *revision*.

    Stops, changing nothing, where the older schema has no room for what is stored.
    """
    with _reported():
        command.downgrade(alembic_config(), revision)


@app.command("current")
def current() -> None:
    """Print the revision the database is currently at."""
    with _reported():
        command.current(alembic_config(), verbose=True)


RESET_WARNING = (
    "This drops all tables: everything collected from Spotify, Discogs and Bandcamp, the"
    " catalog built from it, the queue of jobs and the task history. Only your Spotify login, your"
    " match decisions, your scan settings and your tags, notes, favourites and hidden entries are"
    " kept. Continue?"
)
# Read by migrations ab1200000011 and ab1200000016: without it a downgrade refuses to lose the
# tasks the older schema cannot store.
ERASE_TASKS = "erase_tasks_of_other_sources"
RESET_FAILED = (
    "[danger]The reset failed after dropping the tables. Your logins, match decisions, settings"
    " and own data are safe in the database schema db_reset_stash: fix the cause and run"
    " `db reset` again to get them back.[/danger]"
)


@app.command("reset")
def reset(
    yes: Annotated[bool, Option("--yes", "-y", help="Skip the confirmation prompt.")] = False,
) -> None:
    """Drop every table and re-apply all migrations.

    This deletes all data collected from Spotify, Discogs and Bandcamp, the catalog, and the
    history of tasks.

    Your Spotify login, your match decisions (`catalog link`, `catalog reject`), your scan
    settings and your tags, notes, favourites and hidden entries are carried across.
    Use `auth logout` to unlink the account.
    """
    if not yes:
        typer.confirm(RESET_WARNING, abort=True)

    config = alembic_config()
    config.attributes[ERASE_TASKS] = True
    run_with_context(lambda ctx: ctx.reset_stash.stash())
    try:
        with _reported():
            command.downgrade(config, "base")
    except BaseException:
        # One transaction for all migrations: everything is still there, so drop the copy.
        get_error_console().print("[danger]The reset failed before dropping anything.[/danger]")
        run_with_context(lambda ctx: ctx.reset_stash.restore())
        raise
    try:
        with _reported():
            command.upgrade(config, "head")
        kept = run_with_context(lambda ctx: ctx.reset_stash.restore())
    except BaseException:
        get_error_console().print(RESET_FAILED)
        raise
    if kept.logins:
        console.print(f"[info]Kept {kept.logins} stored login(s).[/info]")
    if kept.decisions:
        console.print(f"[info]Kept {kept.decisions} match decision(s).[/info]")
    if kept.settings:
        console.print(f"[info]Kept {kept.settings} scan setting(s).[/info]")
    if kept.own:
        console.print(f"[info]Kept {kept.own} row(s) of your tags, notes and marks.[/info]")
    console.print("[info]Schema reset to head.[/info]")
