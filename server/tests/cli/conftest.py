from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import replace
from uuid import UUID

import pytest
from typer.testing import CliRunner

from tests.app.fakes import (
    FakeCatalogRepository,
    FakeLibraryGateway,
    FakeResetStash,
    FakeUnitOfWork,
    FakeUserTokens,
    require_login,
)
from tests.conftest import (
    make_settings,
)
from uyecat.app.stop import (
    NO_LIMITS,
    RunLimits,
    StopController,
)
from uyecat.domain.models import (
    ExternalIds,
)
from uyecat.domain.ports import (
    UnitOfWork,
)
from uyecat_tests.factories import (
    ALBUM_ID,
    TRACK_ID,
    make_album,
    make_artist,
    make_link,
    make_track,
)
from uyecat_tests.fakes import (
    FakeGateway,
    FakeTokenStore,
)
from uyemanager.core.container import (
    AppContext,
    AuthMode,
)
from uyemanager.core.settings import (
    Settings,
)


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture
def repository() -> FakeCatalogRepository:
    return FakeCatalogRepository()


@pytest.fixture
def gateway() -> FakeGateway:
    return FakeGateway(
        artist=make_artist(),
        links=[make_link()],
        albums={ALBUM_ID: make_album()},
        album_tracks={ALBUM_ID: [make_track(external_ids=ExternalIds())]},
        full_tracks={TRACK_ID: make_track()},
        search_results=[make_artist()],
    )


@pytest.fixture
def settings() -> Settings:
    return make_settings(client_id="client")


@pytest.fixture
def library() -> FakeLibraryGateway:
    return FakeLibraryGateway()


@pytest.fixture
def token_store() -> FakeTokenStore:
    return FakeTokenStore()


@pytest.fixture
def reset_stash(token_store: FakeTokenStore) -> FakeResetStash:
    return FakeResetStash(token_store)


@pytest.fixture
def context(
    monkeypatch: pytest.MonkeyPatch,
    gateway: FakeGateway,
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
    token_store: FakeTokenStore,
    reset_stash: FakeResetStash,
    settings: Settings,
) -> AppContext:
    """Replace the composition root so commands run against in-memory doubles."""

    def uow_factory(task_id: UUID | None = None) -> UnitOfWork:
        return FakeUnitOfWork(repository, task_id=task_id)

    user_tokens = FakeUserTokens(token_store)

    context = AppContext(
        settings=settings,
        gateway=gateway,
        library=library,
        uow_factory=uow_factory,
        token_store=token_store,
        user_tokens=user_tokens,
        reset_stash=reset_stash,
        stop=StopController(),
    )

    @asynccontextmanager
    async def fake_app_context(
        chosen: Settings,
        *,
        auth: AuthMode = AuthMode.app,
        scopes: Sequence[str] = (),
        limits: RunLimits = NO_LIMITS,
    ) -> AsyncIterator[AppContext]:
        if auth is AuthMode.user:
            require_login(token_store, settings.api.client_id, scopes)
        # A fresh controller per run, so a command's budget flags actually take effect.
        yield replace(context, settings=chosen, stop=StopController(limits))

    monkeypatch.setattr("uyemanager.cli.runner.app_context", fake_app_context)
    # Commands derive the settings they run with from these, and must not read a real ``.env``.
    for module in ("core.settings", "cli.runner", "cli.commands.scrape"):
        monkeypatch.setattr(f"uyemanager.{module}.get_settings", lambda: settings)
    return context
