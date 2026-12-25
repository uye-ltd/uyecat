"""A one-shot local HTTP server that catches the OAuth redirect."""

import asyncio
import html
from contextlib import suppress
from urllib.parse import parse_qs, urlsplit

import structlog

from uyecat.infra.spotify.errors import (
    SpotifyAuthError,
)

log = structlog.get_logger(__name__)

_PAGE = (
    "<!doctype html><meta charset=utf-8><title>uyecat</title>"
    "<body style='font-family:system-ui;padding:3rem'>"
    "<h1>{heading}</h1><p>{detail}</p></body>"
)
_CALLBACK_PATH = "/callback"
# A browser may open a connection ahead of time and never use it.
_READ_TIMEOUT_SECONDS = 10.0


async def wait_for_code(
    host: str,
    port: int,
    state: str,
    *,
    timeout_seconds: float = 300.0,
) -> str:
    """Serve *host:port* until the redirect arrives and return the authorization code.

    Whatever else the browser asks for, such as an icon, gets a 404 and changes nothing.
    The ``state`` must come back unchanged; anything else is treated as forgery and refused
    without touching the code.
    """
    result: asyncio.Future[str] = asyncio.get_running_loop().create_future()

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            path, params = _target_of(await _request_line(reader))
            if path == _CALLBACK_PATH:
                status = "200 OK"
                heading, detail = _resolve(params, state, result)
            else:
                status = "404 Not Found"
                heading, detail = "Not found", "Only the Spotify redirect is served here."
            page = _PAGE.format(heading=html.escape(heading), detail=html.escape(detail))
            writer.write(_response(status, page))
            await writer.drain()
        except TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, OSError:
            log.debug("callback connection sent no usable request")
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
        finally:
            # Leaving the block waits for every connection, including ones that sit idle.
            server.close_clients()


async def _request_line(reader: asyncio.StreamReader) -> str:
    line = await asyncio.wait_for(reader.readuntil(b"\r\n"), _READ_TIMEOUT_SECONDS)
    return line.decode("latin-1")


def _target_of(request_line: str) -> tuple[str, dict[str, list[str]]]:
    parts = request_line.split(" ")
    target = urlsplit(parts[1] if len(parts) > 1 else "/")
    return target.path, parse_qs(target.query)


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


def _response(status: str, body: str) -> bytes:
    payload = body.encode()
    headers = (
        f"HTTP/1.1 {status}\r\n"
        "Content-Type: text/html; charset=utf-8\r\n"
        f"Content-Length: {len(payload)}\r\n"
        "Connection: close\r\n\r\n"
    )
    return headers.encode() + payload
