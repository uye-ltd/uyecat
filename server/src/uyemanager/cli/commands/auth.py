import webbrowser
from typing import Annotated

import structlog
from rich.table import Table
from typer import Context, Option, Typer

from uyecat.infra.spotify import (
    pkce,
)
from uyecat.infra.spotify.callback import (
    wait_for_code,
)
from uyecat.infra.spotify.errors import (
    SpotifyAuthError,
)
from uyecat.infra.spotify.user_auth import (
    UserToken,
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
    get_error_console,
)
from uyemanager.utils.output import (
    OutputFormat,
    render_output,
)

app = Typer(help="Authorize this machine against your Spotify account.")
console = get_console()
log = structlog.get_logger(__name__)


@app.command("login")
def login(
    ctx: Context,
    scope: Annotated[
        list[str] | None,
        Option("--scope", "-s", help="Scope to request. Repeatable; adds to what you have."),
    ] = None,
    no_browser: Annotated[
        bool,
        Option("--no-browser", help="Print the URL instead of opening a browser."),
    ] = False,
) -> None:
    """Authorize through the browser using Authorization Code with PKCE.

    Run this on your own machine: it needs a browser and a port to catch the redirect on.
    The resulting token is stored in Postgres, so containers pick it up with no mounting.
    """
    fmt = resolve_format(ctx)

    async def handler(context: AppContext) -> UserToken:
        settings = context.settings.api
        if not settings.client_id:
            raise SpotifyAuthError("UYECAT_CLIENT_ID is not set")

        existing = await context.token_store.load(settings.client_id)
        wanted = sorted(set(scope or []) | set(existing.scopes if existing else ()))
        if not wanted:
            raise SpotifyAuthError(
                "no scopes requested; pass --scope, e.g. --scope user-library-read"
            )

        challenge = pkce.generate_challenge()
        url = pkce.authorize_url(settings.client_id, settings.redirect_uri, wanted, challenge)
        _prompt(url, fmt, no_browser=no_browser)

        code = await wait_for_code(
            settings.redirect_host,
            settings.redirect_port,
            challenge.state,
            timeout_seconds=settings.login_timeout,
        )
        return await context.user_tokens.exchange_code(code, challenge, settings.redirect_uri)

    token = run_with_context(handler)
    render_output(_payload(token), fmt, text_render=lambda: _render(token, "Logged in"))


@app.command("status")
def status(ctx: Context) -> None:
    """Show whether this machine is authorized, and with which scopes."""
    fmt = resolve_format(ctx)

    async def handler(context: AppContext) -> UserToken | None:
        return await context.token_store.load(context.settings.api.client_id)

    token = run_with_context(handler)
    if token is None:
        render_output(
            {"logged_in": False},
            fmt,
            text_render=lambda: console.print(
                "[warning]Not logged in.[/warning] Run `uyecat auth login --scope ...`"
            ),
        )
        return
    render_output(_payload(token), fmt, text_render=lambda: _render(token, "Authorized"))


@app.command("logout")
def logout(ctx: Context) -> None:
    """Forget the stored authorization."""
    fmt = resolve_format(ctx)

    async def handler(context: AppContext) -> None:
        await context.token_store.delete(context.settings.api.client_id)

    run_with_context(handler)
    render_output(
        {"logged_in": False},
        fmt,
        text_render=lambda: console.print("[info]Logged out.[/info]"),
    )


def _prompt(url: str, fmt: OutputFormat, *, no_browser: bool) -> None:
    # The URL has to be seen, but must not end up in front of the JSON document.
    out = get_error_console() if fmt is OutputFormat.json else console
    out.print("[info]Opening Spotify authorization in your browser…[/info]")
    out.print(url, soft_wrap=True)
    if no_browser or not webbrowser.open(url):
        out.print("[warning]Open the URL above manually to continue.[/warning]")


def _payload(token: UserToken) -> dict[str, object]:
    return {
        "logged_in": True,
        "client_id": token.client_id,
        "scopes": list(token.scopes),
        "expires_at": token.expires_at.isoformat(),
        "obtained_at": token.obtained_at.isoformat(),
    }


def _render(token: UserToken, heading: str) -> None:
    table = Table(title=heading, show_header=False)
    table.add_row("client id", token.client_id)
    table.add_row("scopes", "\n".join(token.scopes) or "—")
    table.add_row("access expires", token.expires_at.isoformat(timespec="seconds"))
    console.print(table)
