from pathlib import Path
from typing import Annotated

import structlog
import typer
from alembic import command
from alembic.config import Config
from typer import Argument, Option, Typer

from spotify_scraper.cli.runner import run_with_context
from spotify_scraper.utils.console import get_console
from spotify_scraper.utils.misc import find_project_root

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


@app.command("upgrade")
def upgrade(
    revision: Annotated[str, Option("--revision", "-r", help="Target revision.")] = "head",
) -> None:
    """Apply migrations up to *revision*."""
    command.upgrade(alembic_config(), revision)


@app.command("downgrade")
def downgrade(
    revision: Annotated[
        str, Argument(help="Target revision, e.g. base. Relative steps need a separator: -- -1.")
    ],
) -> None:
    """Roll migrations back to *revision*."""
    command.downgrade(alembic_config(), revision)


@app.command("current")
def current() -> None:
    """Print the revision the database is currently at."""
    command.current(alembic_config(), verbose=True)


RESET_WARNING = (
    "This drops all tables: everything collected from Spotify, Discogs and Bandcamp, and the"
    " catalog built from it. Only your Spotify login and your match decisions are kept. Continue?"
)
RESET_FAILED = (
    "[danger]The reset failed after dropping the tables. Your logins and match decisions are"
    " safe in the database schema db_reset_stash: fix the cause and run `db reset` again to get"
    " them back.[/danger]"
)


@app.command("reset")
def reset(
    yes: Annotated[bool, Option("--yes", "-y", help="Skip the confirmation prompt.")] = False,
) -> None:
    """Drop every table and re-apply all migrations.

    This deletes all data collected from Spotify, Discogs and Bandcamp, and the catalog.

    Your Spotify login and your match decisions (`catalog link`, `catalog reject`) are carried
    across. Use `auth logout` to unlink the account.
    """
    if not yes:
        typer.confirm(RESET_WARNING, abort=True)

    config = alembic_config()
    run_with_context(lambda ctx: ctx.reset_stash.stash())
    try:
        command.downgrade(config, "base")
    except BaseException:
        # One transaction for all migrations: everything is still there, so drop the copy.
        console.print("[danger]The reset failed before dropping anything.[/danger]")
        run_with_context(lambda ctx: ctx.reset_stash.restore())
        raise
    try:
        command.upgrade(config, "head")
        kept = run_with_context(lambda ctx: ctx.reset_stash.restore())
    except BaseException:
        console.print(RESET_FAILED)
        raise
    if kept.logins:
        console.print(f"[info]Kept {kept.logins} stored login(s).[/info]")
    if kept.decisions:
        console.print(f"[info]Kept {kept.decisions} match decision(s).[/info]")
    console.print("[info]Schema reset to head.[/info]")
