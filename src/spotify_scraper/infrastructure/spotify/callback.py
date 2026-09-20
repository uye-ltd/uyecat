"""A one-shot local HTTP server that catches the OAuth redirect."""

import asyncio
from contextlib import suppress
from urllib.parse import parse_qs, urlsplit

import structlog

from spotify_scraper.infrastructure.spotify.errors import SpotifyAuthError

log = structlog.get_logger(__name__)

_PAGE = (
    "<!doctype html><meta charset=utf-8><title>spotify-scraper</title>"
    "<body style='font-family:system-ui;padding:3rem'>"
    "<h1>{heading}</h1><p>{detail}</p></body>"
)
_READ_LIMIT = 8192


async def wait_for_code(
    host: str,
    port: int,
    state: str,
    *,
    timeout_seconds: float = 300.0,
) -> str:
    """Serve one request on *host:port* and return the authorization code.

    The ``state`` must come back unchanged; anything else is treated as forgery and
    refused without touching the code.
    """
    result: asyncio.Future[str] = asyncio.get_running_loop().create_future()

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            request = await reader.read(_READ_LIMIT)
            params = _query_of(request)
            heading, detail = _resolve(params, state, result)
            writer.write(_response(_PAGE.format(heading=heading, detail=detail)))
            await writer.drain()
        finally:
            writer.close()
            with suppress(ConnectionError):
                await writer.wait_closed()

    server = await asyncio.start_server(handle, host, port)
    async with server:
        try:
            return await asyncio.wait_for(result, timeout_seconds)
        except TimeoutError as exc:
            raise SpotifyAuthError(f"no redirect received within {timeout_seconds:.0f}s") from exc


def _query_of(request: bytes) -> dict[str, list[str]]:
    first_line = request.split(b"\r\n", 1)[0].decode("latin-1")
    parts = first_line.split(" ")
    target = parts[1] if len(parts) > 1 else "/"
    return parse_qs(urlsplit(target).query)


def _resolve(
    params: dict[str, list[str]],
    expected_state: str,
    result: asyncio.Future[str],
) -> tuple[str, str]:
    """Settle *result* from the redirect, and say what to show the browser."""
    if result.done():
        return "Already handled", "You can close this tab."

    error = _first(params, "error")
    if error:
        result.set_exception(SpotifyAuthError(f"authorization refused: {error}"))
        return "Authorization refused", f"Spotify said: {error}"

    if _first(params, "state") != expected_state:
        result.set_exception(SpotifyAuthError("state mismatch; discarding the response"))
        return "Rejected", "The state did not match. Run `auth login` again."

    code = _first(params, "code")
    if not code:
        result.set_exception(SpotifyAuthError("redirect carried no authorization code"))
        return "Rejected", "No authorization code in the redirect."

    result.set_result(code)
    return "Authorized", "You can close this tab and return to the terminal."


def _first(params: dict[str, list[str]], key: str) -> str | None:
    values = params.get(key)
    return values[0] if values else None


def _response(body: str) -> bytes:
    payload = body.encode()
    headers = (
        "HTTP/1.1 200 OK\r\n"
        "Content-Type: text/html; charset=utf-8\r\n"
        f"Content-Length: {len(payload)}\r\n"
        "Connection: close\r\n\r\n"
    )
    return headers.encode() + payload
