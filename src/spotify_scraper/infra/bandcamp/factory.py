"""The one place where Bandcamp implementations are chosen.

To add a permitted implementation: write a class satisfying ``BandcampFetcher`` and one
satisfying ``BandcampParser`` (``domain/bandcamp_ports.py`` holds the contract), then return
them from ``open_bandcamp``. Nothing else in the code base needs to change. Until then it
returns the placeholders, which refuse every call.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from spotify_scraper.core.settings import BandcampSettings
from spotify_scraper.domain.bandcamp_ports import BandcampFetcher, BandcampParser
from spotify_scraper.infra.bandcamp.placeholders import PlaceholderFetcher, PlaceholderParser


@asynccontextmanager
async def open_bandcamp(
    settings: BandcampSettings,
) -> AsyncIterator[tuple[BandcampFetcher, BandcampParser]]:
    """Yield the fetcher and parser for one run; close whatever they hold on exit."""
    del settings  # an implementation reads its rate, timeout and retry ceiling from here
    yield PlaceholderFetcher(), PlaceholderParser()
