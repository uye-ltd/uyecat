"""The one place where Bandcamp implementations are chosen.

To change how Bandcamp is read: write a class satisfying ``BandcampFetcher`` and one
satisfying ``BandcampParser`` (``domain/bandcamp_ports.py`` holds the contract), then return
them from ``open_bandcamp``. Nothing else in the code base needs to change.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from uyecat.core.settings import BandcampSettings
from uyecat.domain.bandcamp_ports import BandcampFetcher, BandcampParser
from uyecat.infra.bandcamp.client import BandcampHttpClient, build_http_client
from uyecat.infra.bandcamp.fetcher import HttpBandcampFetcher
from uyecat.infra.bandcamp.parser import HtmlBandcampParser


@asynccontextmanager
async def open_bandcamp(
    settings: BandcampSettings,
) -> AsyncIterator[tuple[BandcampFetcher, BandcampParser]]:
    """Yield the fetcher and parser for one run; close whatever they hold on exit."""
    http = build_http_client(settings)
    try:
        client = BandcampHttpClient(http, settings)
        yield HttpBandcampFetcher(client), HtmlBandcampParser()
    finally:
        await http.aclose()
