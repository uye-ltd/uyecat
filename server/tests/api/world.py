"""The application over an in-memory queue and sources that answer as told."""

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import httpx
from fastapi import FastAPI

from tests.api.collection import (
    FakeBrowse,
    FakeDecisions,
    FakeOwn,
)
from tests.api.realm import (
    FakeRealm,
)
from tests.api.spotify_fakes import (
    REDIRECT_URI,
    FakePendingLogins,
    FakeSpotifyStore,
)
from tests.conftest import (
    make_settings,
)
from tests.jobs.fakes import (
    BANDCAMP,
    DEFAULTS,
    DISCOGS,
    NOW,
    SPOTIFY,
    Clock,
    FakeCatalogState,
    FakeJobDatabase,
)
from uyecat.domain.errors import (
    ScraperError,
)
from uyecat.domain.models import (
    RateLimit,
    TaskSource,
)
from uyecat_tests.helpers import make_api_settings
from uyemanager.api.main import (
    create_app,
)
from uyemanager.app.browse import (
    BrowseCatalogUseCase,
    BrowseLibraryUseCase,
)
from uyemanager.app.curation import (
    CurationUseCase,
)
from uyemanager.app.decide import (
    DecideMatchUseCase,
    ListDecisionsUseCase,
    ReviewMatchesUseCase,
)
from uyemanager.app.spotify_login import (
    SpotifyLoginUseCase,
)
from uyemanager.core.container import (
    PLAYER_SCOPES,
    ApiContext,
)
from uyemanager.core.settings import (
    ServerSettings,
    Settings,
)
from uyemanager.domain.spotify_account import (
    SpotifyAccount,
)
from uyemanager.infra.spotify_authorizer import (
    SpotifyAuthorizer,
)
from uyemanager.infra.spotify_player import (
    SpotifyPlayerTokens,
)
from uyemanager.jobs.build_queue import (
    CatalogBuildsUseCase,
)
from uyemanager.jobs.goals import (
    SubjectKind,
)
from uyemanager.jobs.manage import (
    ManageJobsUseCase,
)
from uyemanager.jobs.models import (
    JobRequest,
    Subject,
)
from uyemanager.jobs.outbox import (
    NotificationsUseCase,
)
from uyemanager.jobs.preview import (
    Cost,
    PreviewJobUseCase,
)
from uyemanager.jobs.reparse_queue import (
    ReparseRequestsUseCase,
)
from uyemanager.jobs.settings import (
    ScanSettings,
)
from uyemanager.jobs.status import (
    StatusUseCase,
)
from uyemanager.jobs.work_queue import (
    WorkQueue,
)

API = "/api/v1"
SPOTIFY_ARTIST = "4" * 22


class FakeSource:
    """A source that finds one artist and prices a job at ten requests, or fails."""

    def __init__(self, key: str) -> None:
        self.key = key
        self.failure: ScraperError | None = None
        self.request_count = 0

    async def find(self, kind: SubjectKind, query: str) -> Sequence[Subject]:  # noqa: ARG002
        self._ask()
        return [Subject(self.key, query, "https://example.test", "a detail")]

    async def cost(self, request: JobRequest, settings: ScanSettings) -> Cost:  # noqa: ARG002
        self._ask()
        return Cost(10)

    def _ask(self) -> None:
        self.request_count += 1
        if self.failure:
            raise self.failure


@dataclass
class World:
    database: FakeJobDatabase = field(default_factory=FakeJobDatabase)
    catalog: FakeCatalogState = field(default_factory=FakeCatalogState)
    browse: FakeBrowse = field(default_factory=FakeBrowse)
    decisions: FakeDecisions = field(default_factory=FakeDecisions)
    own: FakeOwn = field(default_factory=FakeOwn)
    clock: Clock = field(default_factory=Clock)
    realm: FakeRealm = field(default_factory=FakeRealm)
    database_up: bool = True
    scopes: tuple[str, ...] | None = ("user-follow-read",)
    renewal_failed_at: datetime | None = None
    sources: dict[TaskSource, FakeSource] = field(
        default_factory=lambda: {
            SPOTIFY: FakeSource(SPOTIFY_ARTIST),
            DISCOGS: FakeSource("42"),
            BANDCAMP: FakeSource("https://burial.bandcamp.com"),
        }
    )
    spotify: FakeSpotifyStore = field(default_factory=FakeSpotifyStore)
    pending: FakePendingLogins = field(default_factory=FakePendingLogins)
    # What a login is set up with; None leaves the web login not configured.
    redirect_uri: str | None = REDIRECT_URI
    context: ApiContext | None = None
    # Whether a service to send messages through is configured.
    notifications: bool = True

    def queue(self, worker: str = "worker") -> WorkQueue:
        return WorkQueue(self.database, worker, defaults=DEFAULTS, clock=self.clock)

    @asynccontextmanager
    async def open(self, _: Settings) -> AsyncIterator[ApiContext]:
        async def account() -> SpotifyAccount | None:
            if self.scopes is None:
                return None
            return SpotifyAccount(self.scopes, "Listener", NOW, self.renewal_failed_at)

        async def rate_limits() -> list[RateLimit]:
            return []

        async def database_answers() -> bool:
            return self.database_up

        self.catalog.decisions = self.decisions
        builds = CatalogBuildsUseCase(self.database, self.catalog.uows, clock=self.clock)
        api = make_api_settings(client_id="client", max_retries=0)
        http = httpx.AsyncClient()
        login = SpotifyLoginUseCase(
            self.spotify,
            self.pending,
            SpotifyAuthorizer(http, api, self.spotify),
            client_id=api.client_id,
            redirect_uri=self.redirect_uri,
            scopes=("user-follow-read", "user-library-read"),
            player_scopes=PLAYER_SCOPES,
            clock=self.clock,
        )
        self.context = ApiContext(
            spotify=login,
            player=SpotifyPlayerTokens(http, api, self.spotify, scopes=PLAYER_SCOPES),
            manage=ManageJobsUseCase(self.database, defaults=DEFAULTS, clock=self.clock),
            builds=builds,
            reparse=ReparseRequestsUseCase(self.database, clock=self.clock),
            notifications=NotificationsUseCase(
                self.database, configured=self.notifications, clock=self.clock
            ),
            preview=PreviewJobUseCase(
                self.sources,
                self.database,
                rates={SPOTIFY: 8, DISCOGS: 1, BANDCAMP: 0.5},
                clock=self.clock,
            ),
            status=StatusUseCase(
                self.database,
                builds,
                configured={SPOTIFY: True, DISCOGS: True, BANDCAMP: True},
                account=account,
                needed_scopes=("user-follow-read",),
                rate_limits=rate_limits,
                clock=self.clock,
            ),
            catalog=BrowseCatalogUseCase(self.browse.uow),
            collection=BrowseLibraryUseCase(self.browse.uow),
            review=ReviewMatchesUseCase(self.catalog.uows, discogs=True),
            decide=DecideMatchUseCase(self.catalog.uows),
            decisions=ListDecisionsUseCase(self.catalog.uows),
            own=CurationUseCase(self.own.uow),
            identities=self.realm.verifier(),
            database_answers=database_answers,
        )
        async with http:
            yield self.context


def api_settings(**server: Any) -> Settings:  # noqa: ANN401
    server = {"environment": "test"} | server
    return make_settings().model_copy(
        update={"server": ServerSettings(_env_file=None, **server)}  # type: ignore[call-arg]
    )


@asynccontextmanager
async def serving(
    application: FastAPI, token: str | None = None
) -> AsyncIterator[httpx.AsyncClient]:
    """Run the application, its lifespan included, and yield a client of it."""
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://localhost", headers=headers
        ) as client:
            yield client


def build_app(world: World, **server: Any) -> FastAPI:  # noqa: ANN401
    return create_app(api_settings(**server), world.open)


__all__ = ["API", "NOW", "SPOTIFY_ARTIST", "World", "api_settings", "build_app", "serving"]
