"""Which URLs a Bandcamp page may be read from."""

from collections.abc import Sequence

import httpx
import pytest
import respx

from uyecat.domain.errors import (
    InvalidBandcampUrlError,
)
from uyecat.infra.bandcamp.client import (
    BandcampHttpClient,
)
from uyecat.infra.bandcamp.errors import (
    BandcampHttpError,
)
from uyecat.infra.bandcamp.guard import (
    check_public,
)
from uyecat.infra.http.ratelimit import (
    AsyncTokenBucket,
)
from uyecat_tests.helpers import (
    make_bandcamp_settings,
)

ADDRESSES = {
    "music.example.com": ["93.184.215.14", "2606:2800:21f:cb07:6820:80da:af6b:8b2c"],
    "inside.example.com": ["93.184.215.14", "10.0.0.7"],
    "local.example.com": ["127.0.0.1"],
    "link.example.com": ["fe80::1%en0"],
    "mapped.example.com": ["::ffff:192.168.1.1"],
    "metadata.example.com": ["169.254.169.254"],
    "group.example.com": ["224.0.0.1"],
}


async def resolve(host: str) -> Sequence[str]:
    if host not in ADDRESSES:
        raise OSError("no such host")
    return ADDRESSES[host]


@pytest.mark.parametrize(
    "url", ["https://music.example.com/music", "https://music.example.com:443"]
)
async def test_a_public_host_may_be_asked(url: str) -> None:
    await check_public(url, resolve)


@pytest.mark.parametrize(
    "url",
    [
        "http://music.example.com",
        "ftp://music.example.com",
        "https:///music",
        "https://user:secret@music.example.com",
        "https://music.example.com:8443",
        "https://127.0.0.1/",
        "https://93.184.215.14/",
        "https://[::1]/",
        "https://2130706433/",
        "https://0x7f.0.0.0x1/",
        "https://inside.example.com",
        "https://local.example.com",
        "https://link.example.com",
        "https://mapped.example.com",
        "https://metadata.example.com",
        "https://group.example.com",
    ],
)
async def test_anything_else_is_refused(url: str) -> None:
    with pytest.raises(InvalidBandcampUrlError) as refusal:
        await check_public(url, resolve)
    assert "secret" not in str(refusal.value)


@respx.mock
async def test_a_redirect_is_checked_before_it_is_followed() -> None:
    respx.get("https://music.example.com/music").mock(
        return_value=httpx.Response(302, headers={"Location": "https://local.example.com/x"})
    )
    inside = respx.get("https://local.example.com/x")
    async with httpx.AsyncClient() as http:
        client = BandcampHttpClient(
            http, make_bandcamp_settings(), bucket=AsyncTokenBucket(1000.0), resolve=resolve
        )
        with pytest.raises(InvalidBandcampUrlError):
            await client.get("https://music.example.com/music")
    assert not inside.called
    assert client.request_count == 1


async def test_a_host_that_cannot_be_resolved_is_retried_and_then_fails() -> None:
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    async with httpx.AsyncClient() as http:
        client = BandcampHttpClient(http, make_bandcamp_settings(), sleep=sleep, resolve=resolve)
        with pytest.raises(BandcampHttpError, match="ConnectError"):
            await client.get("https://gone.example.com")
    assert len(waits) == 3
    assert client.request_count == 0
