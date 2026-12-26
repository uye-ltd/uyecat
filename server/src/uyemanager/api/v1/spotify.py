from fastapi import APIRouter, Response, status

from uyemanager.api.dependencies import (
    Context,
    Editor,
)
from uyemanager.api.errors import (
    problem_responses,
)
from uyemanager.api.v1.schemas.spotify import (
    SpotifyAuthorizationOut,
    SpotifyLoginOut,
    SpotifyPlayerTokenOut,
    SpotifyReturn,
)

router = APIRouter(prefix="/spotify", tags=["spotify"], responses=problem_responses(409))


@router.get("/login")
async def show(context: Context) -> SpotifyLoginOut:
    """Return who is logged in to Spotify and what the login lacks. Gives no token."""
    return SpotifyLoginOut.of(await context.spotify.show())


@router.post("/login")
async def start(context: Context, editor: Editor) -> SpotifyAuthorizationOut:
    """Start a login: send the browser to the address that comes back."""
    return SpotifyAuthorizationOut(authorize_url=await context.spotify.start(editor.subject))


@router.post("/callback", status_code=status.HTTP_204_NO_CONTENT)
async def finish(sent: SpotifyReturn, context: Context, editor: Editor) -> None:
    """Take what Spotify sent back to the page of the client. It is in the body to stay unlogged."""
    await context.spotify.finish(editor.subject, sent.state, code=sent.code, error=sent.error)


@router.delete("/login", status_code=status.HTTP_204_NO_CONTENT)
async def forget(context: Context) -> None:
    """Log out of Spotify: the stored tokens are deleted."""
    await context.spotify.forget()


@router.post("/player-token")
async def player_token(context: Context, response: Response) -> SpotifyPlayerTokenOut:
    """Give the browser an access token of the login for the Web Playback SDK, and no more."""
    response.headers["Cache-Control"] = "no-store"
    token = await context.player.issue()
    return SpotifyPlayerTokenOut(access_token=token.access_token, expires_at=token.expires_at)
