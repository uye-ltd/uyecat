"""The local redirect catcher, exercised over a real socket."""

import asyncio
import socket

import httpx
import pytest

from uyecat.infra.spotify.callback import (
    wait_for_code,
)
from uyecat.infra.spotify.errors import (
    SpotifyAuthError,
)

HOST = "127.0.0.1"
STATE = "the-expected-state"


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind((HOST, 0))
        port: int = probe.getsockname()[1]
        return port


async def redirect(port: int, query: str) -> httpx.Response:
    """Hit the callback the way the browser would, once the server is listening."""
    async with httpx.AsyncClient(timeout=5.0) as client:
        for _ in range(50):
            try:
                return await client.get(f"http://{HOST}:{port}/callback?{query}")
            except httpx.ConnectError:
                await asyncio.sleep(0.02)
    raise AssertionError("callback server never accepted a connection")


async def drive(query: str) -> tuple[str | Exception, httpx.Response]:
    port = free_port()
    waiting = asyncio.create_task(wait_for_code(HOST, port, STATE, timeout_seconds=5))
    response = await redirect(port, query)
    try:
        return await waiting, response
    except SpotifyAuthError as exc:
        return exc, response


async def test_a_matching_redirect_yields_the_code() -> None:
    result, response = await drive(f"code=abc123&state={STATE}")

    assert result == "abc123"
    assert response.status_code == httpx.codes.OK
    assert "Authorized" in response.text


async def test_a_mismatched_state_is_refused() -> None:
    result, response = await drive("code=abc123&state=forged")

    assert isinstance(result, SpotifyAuthError)
    assert "state mismatch" in str(result)
    assert "Rejected" in response.text


async def test_a_denied_authorization_is_reported() -> None:
    result, response = await drive(f"error=access_denied&state={STATE}")

    assert isinstance(result, SpotifyAuthError)
    assert "access_denied" in str(result)
    assert "refused" in response.text.lower()


async def test_a_redirect_without_a_code_is_refused() -> None:
    result, _ = await drive(f"state={STATE}")

    assert isinstance(result, SpotifyAuthError)
    assert "no authorization code" in str(result)


async def test_waiting_gives_up() -> None:
    with pytest.raises(SpotifyAuthError, match="no redirect received"):
        await wait_for_code(HOST, free_port(), STATE, timeout_seconds=0.05)


async def test_the_state_is_checked_before_the_code_is_read() -> None:
    """A forged redirect must not hand back a code even when one is present."""
    result, _ = await drive("code=attacker-code&state=wrong")

    assert isinstance(result, SpotifyAuthError)


async def test_other_requests_do_not_end_the_login() -> None:
    port = free_port()
    waiting = asyncio.create_task(wait_for_code(HOST, port, STATE, timeout_seconds=5))
    await asyncio.sleep(0.05)
    async with httpx.AsyncClient(timeout=5.0) as client:
        icon = await client.get(f"http://{HOST}:{port}/favicon.ico")
    await redirect(port, f"code=abc123&state={STATE}")

    assert icon.status_code == httpx.codes.NOT_FOUND
    assert await waiting == "abc123"


async def test_an_idle_connection_does_not_hold_the_login_up() -> None:
    """Browsers open spare connections; the server used to wait for them forever."""
    port = free_port()
    waiting = asyncio.create_task(wait_for_code(HOST, port, STATE, timeout_seconds=5))
    await asyncio.sleep(0.05)
    _, spare = await asyncio.open_connection(HOST, port)
    try:
        await redirect(port, f"code=abc123&state={STATE}")

        assert await asyncio.wait_for(waiting, timeout=2) == "abc123"
    finally:
        spare.close()


async def test_the_error_is_shown_as_text() -> None:
    _, response = await drive(f"error=%3Cscript%3E&state={STATE}")

    assert "<script>" not in response.text
    assert "&lt;script&gt;" in response.text
