from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Annotated

import structlog
import typer
from alembic import command
from alembic.config import Config
from typer import Argument, Option, Typer

from spotify_scraper.cli.runner import run_with_context
from spotify_scraper.core.container import AppContext
from spotify_scraper.infrastructure.spotify.user_auth import UserToken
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


@app.command("reset")
def reset(
    yes: Annotated[bool, Option("--yes", "-y", help="Skip the confirmation prompt.")] = False,
) -> None:
    """Drop every table and re-apply all migrations. This deletes all scraped data.

    Your Spotify login is carried across: resetting the scrape is not the same as
    unlinking the account. Use `auth logout` for that.
    """
    if not yes:
        typer.confirm("This drops all tables and their data. Continue?", abort=True)

    tokens = run_with_context(lambda ctx: ctx.token_store.load_all())
    config = alembic_config()
    command.downgrade(config, "base")
    command.upgrade(config, "head")
    if tokens:
        run_with_context(_restore(tokens))
        console.print(f"[info]Kept {len(tokens)} stored login(s).[/info]")
    console.print("[info]Schema reset to head.[/info]")


def _restore(tokens: Sequence[UserToken]) -> Callable[[AppContext], Awaitable[None]]:
    async def handler(context: AppContext) -> None:
        for token in tokens:
            await context.token_store.save(token)

    return handler
