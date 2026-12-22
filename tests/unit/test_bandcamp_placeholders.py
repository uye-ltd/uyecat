"""The placeholders refuse everything and never touch the network."""

import httpx
import pytest
import respx

from tests.conftest import make_bandcamp_settings
from uyecat.domain.bandcamp import (
    BandcampDocument,
    BandcampDocumentKind,
    BandcampLocator,
)
from uyecat.domain.errors import BandcampError, ScraperError
from uyecat.infra.bandcamp.errors import (
    NOT_IMPLEMENTED_MESSAGE,
    BandcampNotImplementedError,
)
from uyecat.infra.bandcamp.factory import open_bandcamp
from uyecat.infra.bandcamp.fetcher import HttpBandcampFetcher
from uyecat.infra.bandcamp.parser import HtmlBandcampParser
from uyecat.infra.bandcamp.placeholders import PlaceholderFetcher, PlaceholderParser

LOCATOR = BandcampLocator(BandcampDocumentKind.account, "https://band.example.com")
DOCUMENT = BandcampDocument(url="https://band.example.com", body="")


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_: object, **__: object) -> None:
        raise AssertionError("a placeholder tried to send an HTTP request")

    monkeypatch.setattr(httpx.AsyncClient, "send", refuse)
    monkeypatch.setattr(httpx.Client, "send", refuse)


def test_the_error_is_a_scraper_error_that_explains_itself() -> None:
    error = BandcampNotImplementedError()

    assert isinstance(error, BandcampError)
    assert isinstance(error, ScraperError)
    assert str(error) == NOT_IMPLEMENTED_MESSAGE
    assert "not available" in str(error)
    assert "BandcampFetcher" in str(error)
    assert "BandcampParser" in str(error)


@respx.mock
async def test_the_fetcher_refuses_without_a_request() -> None:
    fetcher = PlaceholderFetcher()

    with pytest.raises(BandcampNotImplementedError):
        fetcher.check_ready()
    with pytest.raises(BandcampNotImplementedError):
        await fetcher.fetch(LOCATOR)

    assert fetcher.request_count == 0
    assert len(respx.calls) == 0


def test_the_parser_refuses_everything() -> None:
    parser = PlaceholderParser()

    with pytest.raises(BandcampNotImplementedError):
        parser.parse_account(DOCUMENT)
    with pytest.raises(BandcampNotImplementedError):
        parser.parse_listing(DOCUMENT)
    with pytest.raises(BandcampNotImplementedError):
        parser.parse_release(DOCUMENT)


async def test_the_factory_hands_out_the_real_implementations() -> None:
    async with open_bandcamp(make_bandcamp_settings()) as (fetcher, parser):
        assert isinstance(fetcher, HttpBandcampFetcher)
        assert isinstance(parser, HtmlBandcampParser)
