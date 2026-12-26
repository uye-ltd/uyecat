from datetime import UTC, datetime, timedelta

import pytest
from pydantic import SecretStr

from tests.conftest import (
    make_settings,
)
from uyecat.domain.discogs_ports import (
    DiscogsGateway,
)
from uyecat.domain.ports import (
    CatalogGateway,
    CatalogRepository,
)
from uyecat.infra.discogs.errors import (
    DiscogsAuthError,
)
from uyecat.infra.discogs.gateway import (
    DiscogsApiGateway,
)
from uyecat.infra.spotify.errors import (
    SpotifyAuthError,
)
from uyecat.infra.spotify.gateway import (
    SpotifyCatalogGateway,
)
from uyecat.infra.spotify.user_auth import (
    UserToken,
)
from uyecat_tests.fakes import (
    FakeTokenStore,
)
from uyecat_tests.helpers import (
    make_discogs_settings,
)
from uyemanager.core.container import (
    AuthMode,
    api_context,
    app_context,
    discogs_context,
    jobs_context,
    preview_context,
)
from uyemanager.core.settings import (
    KeycloakSettings,
    Settings,
)
from uyemanager.infra.db.discogs.uow import (
    SqlAlchemyDiscogsUnitOfWork,
)
from uyemanager.infra.db.jobs.uow import (
    SqlAlchemyJobUnitOfWork,
)
from uyemanager.infra.db.uow import (
    SqlAlchemyUnitOfWork,
)
from uyemanager.jobs.preview import (
    PreviewJobUseCase,
)
from uyemanager.jobs.work_queue import (
    WorkQueue,
)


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


async def test_a_user_context_needs_a_login_even_without_scopes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Otherwise the run finds out on its first request, when its task exists already."""
    settings = make_settings(client_id="client")
    store = FakeTokenStore()
    monkeypatch.setattr("uyemanager.core.container.SqlAlchemyTokenStore", lambda *_, **__: store)

    with pytest.raises(SpotifyAuthError, match=r"not logged in; run `uyecat auth login --scope \S"):
        async with app_context(settings, auth=AuthMode.user):
            pytest.fail("opened without a login")

    now = datetime.now(UTC)
    store.tokens["client"] = UserToken(
        client_id="client",
        access_token="access",
        refresh_token="refresh",
        expires_at=now + timedelta(hours=1),
        scopes=("user-follow-read",),
        obtained_at=now,
    )
    async with app_context(settings, auth=AuthMode.user) as context:
        assert await context.user_tokens.token() == "access"


async def test_the_discogs_context_needs_no_spotify_credentials() -> None:
    settings = make_settings(discogs=make_discogs_settings(token=SecretStr("x")))
    assert not settings.api.has_credentials

    async with discogs_context(settings) as context:
        assert isinstance(context.gateway, DiscogsApiGateway)
        gateway: DiscogsGateway = context.gateway
        assert gateway is not None
        assert isinstance(context.uow_factory(), SqlAlchemyDiscogsUnitOfWork)
        assert context.settings is settings


@pytest.mark.parametrize("token", ["", "  "])
async def test_the_discogs_context_needs_a_token_unless_told_otherwise(token: str) -> None:
    settings = make_settings(discogs=make_discogs_settings(token=SecretStr(token)))

    with pytest.raises(DiscogsAuthError, match="UYECAT_DISCOGS_TOKEN"):
        async with discogs_context(settings):
            pytest.fail("opened without a token")

    async with discogs_context(settings, needs_token=False) as context:
        assert context.settings is settings


async def test_the_job_queue_needs_no_credentials(settings: Settings) -> None:
    async with jobs_context(settings) as context:
        assert isinstance(context.uow_factory(), SqlAlchemyJobUnitOfWork)
        assert isinstance(context.work_queue("w"), WorkQueue)
        assert context.defaults.market == settings.scrape.market


async def test_previews_open_without_a_login_or_a_token() -> None:
    """What a source lacks is said in its answer, so the others can still be asked."""
    settings = make_settings(discogs=make_discogs_settings(token=SecretStr("")))
    async with preview_context(settings) as preview:
        assert isinstance(preview, PreviewJobUseCase)


async def test_the_api_context_reaches_for_nothing_before_a_request() -> None:
    realm = KeycloakSettings(
        _env_file=None,  # type: ignore[call-arg]
        issuer="https://auth.invalid/realms/uye",
        internal_url="http://keycloak.invalid/realms/uye",
    )
    settings = make_settings(client_id="client").model_copy(update={"keycloak": realm})

    async with api_context(settings) as context:
        assert context.identities is not None
    async with api_context(make_settings()) as context:
        assert context.identities is None
