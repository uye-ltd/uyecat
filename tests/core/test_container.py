import pytest

from spotify_scraper.core.container import app_context
from spotify_scraper.core.settings import Settings
from spotify_scraper.domain.ports import CatalogGateway, CatalogRepository
from spotify_scraper.infrastructure.db.uow import SqlAlchemyUnitOfWork
from spotify_scraper.infrastructure.spotify.gateway import SpotifyCatalogGateway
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
