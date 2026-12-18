import pytest

from spotify_scraper.core.container import app_context, discogs_context
from spotify_scraper.core.settings import Settings
from spotify_scraper.domain.discogs_ports import DiscogsGateway
from spotify_scraper.domain.ports import CatalogGateway, CatalogRepository
from spotify_scraper.infra.db.discogs.uow import SqlAlchemyDiscogsUnitOfWork
from spotify_scraper.infra.db.uow import SqlAlchemyUnitOfWork
from spotify_scraper.infra.discogs.gateway import DiscogsApiGateway
from spotify_scraper.infra.spotify.gateway import SpotifyCatalogGateway
from tests.conftest import make_settings


@pytest.fixture
def settings() -> Settings:
    return make_settings()


async def test_the_context_wires_the_real_adapters(settings: Settings) -> None:
    async with app_context(settings) as context:
        assert isinstance(context.gateway, SpotifyCatalogGateway)
        assert isinstance(context.gateway, CatalogGateway)
        assert isinstance(context.uow_factory(), SqlAlchemyUnitOfWork)


async def test_the_unit_of_work_exposes_the_catalog_repository(settings: Settings) -> None:
    async with app_context(settings) as context, context.uow_factory() as uow:
        assert isinstance(uow.catalog, CatalogRepository)


async def test_the_settings_travel_with_the_context(settings: Settings) -> None:
    async with app_context(settings) as context:
        assert context.settings is settings


async def test_the_discogs_context_needs_no_spotify_credentials() -> None:
    settings = make_settings()
    assert not settings.api.has_credentials

    async with discogs_context(settings) as context:
        assert isinstance(context.gateway, DiscogsApiGateway)
        gateway: DiscogsGateway = context.gateway
        assert gateway is not None
        assert isinstance(context.uow_factory(), SqlAlchemyDiscogsUnitOfWork)
        assert context.settings is settings
