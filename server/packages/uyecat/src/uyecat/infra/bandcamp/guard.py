"""Which addresses may be asked for a Bandcamp page.

A label may serve its page from its own domain, so there is no list of hosts to allow. A URL
comes from a person or from a page, and whoever runs this can reach hosts the page cannot, so
only public ones are asked: over https, by name, on the default port, without credentials.

A host is resolved here and again by the HTTP client, so a name that changes its address in
between gets through.
"""

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable, Sequence

import httpx

from uyecat.domain.errors import (
    InvalidBandcampUrlError,
)

Resolver = Callable[[str], Awaitable[Sequence[str]]]


async def resolve_host(host: str) -> Sequence[str]:
    """Return the addresses of *host*. Raises ``OSError`` when it has none."""
    found = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return [str(entry[4][0]) for entry in found]


async def check_public(url: str, resolve: Resolver) -> None:
    """Refuse a URL that does not lead to a public web server.

    Raises:
        InvalidBandcampUrlError: the URL may not be asked for.
        OSError: the host cannot be resolved.
    """
    try:
        parsed = httpx.URL(url)
    except httpx.InvalidURL as exc:
        raise InvalidBandcampUrlError(f"not a usable URL: {url!r} ({exc})") from exc
    if parsed.scheme != "https" or not parsed.host:
        raise InvalidBandcampUrlError(f"not an https URL with a host: {url!r}")
    # Without quoting the URL, which would repeat the password.
    if parsed.userinfo:
        raise InvalidBandcampUrlError(f"a URL of {parsed.host} must not carry credentials")
    if parsed.port is not None:
        raise InvalidBandcampUrlError(f"a URL must not name a port: {url!r}")
    if _is_address(parsed.host):
        raise InvalidBandcampUrlError(f"a host must be given by name: {url!r}")
    for address in await resolve(parsed.host):
        ip = ipaddress.ip_address(address.partition("%")[0])
        if not ip.is_global or ip.is_multicast:
            raise InvalidBandcampUrlError(f"{parsed.host} is not a public host")


def _is_address(host: str) -> bool:
    """Whether *host* is an IP address, in any of the spellings a resolver reads as one."""
    last = host.rstrip(".").rpartition(".")[2].lower()
    return ":" in host or last.isdigit() or last.startswith("0x")
