"""Composition root: wires infrastructure adapters for the CLI commands."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import timedelta
from enum import StrEnum
from functools import partial
from typing import Final
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from uyecat.app.dto import (
    ScrapeRequest,
)
from uyecat.app.estimates import (
    ReadRates,
)
from uyecat.app.scan_library import (
    OWNED_ONLY_SCOPE,
    LibrarySource,
)
from uyecat.app.stop import (
    NO_LIMITS,
    RunLimits,
    StopController,
)
from uyecat.domain.bandcamp_ports import (
    BandcampFetcher,
    BandcampParser,
    BandcampUnitOfWorkFactory,
)
from uyecat.domain.discogs_ports import (
    DiscogsGateway,
    DiscogsPayloadDecoder,
    DiscogsUnitOfWorkFactory,
)
from uyecat.domain.errors import (
    DatabaseUnavailableError,
)
from uyecat.domain.models import (
    ArtistReference,
    RateLimit,
    TaskSource,
)
from uyecat.domain.ports import (
    CatalogGateway,
    LibraryGateway,
    PayloadDecoder,
    UnitOfWork,
    UnitOfWorkFactory,
)
from uyecat.infra.bandcamp.factory import (
    open_bandcamp,
)
from uyecat.infra.discogs.client import (
    DiscogsHttpClient,
)
from uyecat.infra.discogs.client import (
    build_http_client as build_discogs_http_client,
)
from uyecat.infra.discogs.errors import (
    DiscogsAuthError,
)
from uyecat.infra.discogs.gateway import (
    DiscogsApiGateway,
    DiscogsPayloadReader,
)
from uyecat.infra.spotify.auth import (
    ClientCredentialsTokenProvider,
)
from uyecat.infra.spotify.client import (
    SpotifyHttpClient,
    TokenProvider,
    build_http_client,
)
from uyecat.infra.spotify.decoder import (
    SpotifyPayloadDecoder,
)
from uyecat.infra.spotify.gateway import (
    SpotifyCatalogGateway,
)
from uyecat.infra.spotify.library_gateway import (
    SpotifyLibraryGateway,
)
from uyecat.infra.spotify.refs import (
    parse_artist_ref,
    parse_playlist_ref,
)
from uyecat.infra.spotify.user_auth import (
    TokenStore,
    UserAuthenticator,
    UserTokenProvider,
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
from uyemanager.app.reparse import (
    ReparseStoredUseCase,
)
from uyemanager.app.spotify_login import (
    SpotifyLoginUseCase,
)
from uyemanager.core.settings import (
    KeycloakSettings,
    Settings,
)
from uyemanager.domain.catalog_ports import (
    CatalogUnitOfWorkFactory,
)
from uyemanager.domain.ports import (
    ResetStash,
)
from uyemanager.domain.spotify_account import (
    PlayerTokens,
    SpotifyAccount,
)
from uyemanager.infra.alerter import (
    open_alerter,
)
from uyemanager.infra.db.bandcamp.uow import (
    SqlAlchemyBandcampUnitOfWork,
)
from uyemanager.infra.db.browse.uow import (
    SqlAlchemyBrowseUnitOfWork,
)
from uyemanager.infra.db.catalog.uow import (
    SqlAlchemyCatalogUnitOfWork,
)
from uyemanager.infra.db.curation.uow import (
    SqlAlchemyCurationUnitOfWork,
)
from uyemanager.infra.db.discogs.uow import (
    SqlAlchemyDiscogsUnitOfWork,
)
from uyemanager.infra.db.engine import (
    create_engine,
    create_session_factory,
)
from uyemanager.infra.db.jobs.uow import (
    SqlAlchemyJobUnitOfWork,
)
from uyemanager.infra.db.migrations import (
    upgrade_database,
)
from uyemanager.infra.db.payload_counts import (
    count_payloads,
)
from uyemanager.infra.db.reset_stash import (
    SqlAlchemyResetStash,
)
from uyemanager.infra.db.spotify_logins import (
    SqlAlchemyPendingLogins,
)
from uyemanager.infra.db.token_store import (
    SqlAlchemyTokenStore,
)
from uyemanager.infra.db.uow import (
    SqlAlchemyUnitOfWork,
)
from uyemanager.infra.keycloak import (
    IdentityVerifier,
    open_keycloak,
)
from uyemanager.infra.spotify_authorizer import (
    SpotifyAuthorizer,
)
from uyemanager.infra.spotify_player import (
    SpotifyPlayerTokens,
)
from uyemanager.jobs.build_queue import (
    BuildQueue,
    CatalogBuildsUseCase,
)
from uyemanager.jobs.manage import (
    ManageJobsUseCase,
)
from uyemanager.jobs.outbox import (
    NotificationSender,
    NotificationsUseCase,
)
from uyemanager.jobs.ports import (
    JobUnitOfWorkFactory,
)
from uyemanager.jobs.preview import (
    PreviewJobUseCase,
)
from uyemanager.jobs.preview_sources import (
    BandcampPreview,
    DiscogsPreview,
    SpotifyPreview,
)
from uyemanager.jobs.reparse_queue import (
    ReparseQueue,
    ReparseRequestsUseCase,
)
from uyemanager.jobs.status import (
    StatusUseCase,
)
from uyemanager.jobs.work_queue import (
    WorkQueue,
)

__all__ = [
    "ApiContext",
    "AppContext",
    "AuthMode",
    "BandcampContext",
    "CatalogContext",
    "DiscogsContext",
    "JobsContext",
    "api_context",
    "app_context",
    "bandcamp_context",
    "catalog_context",
    "discogs_context",
    "jobs_context",
    "preview_context",
    "scrape_defaults",
]


_PING_TIMEOUT: Final = 3.0

DISCOGS_NEEDS_CONFIG = (
    "Discogs commands need a token: set UYECAT_DISCOGS_TOKEN "
    "(a personal access token from discogs.com/settings/developers)"
)


class AuthMode(StrEnum):
    """Which authorization a command runs under.

    ``user`` also covers the catalog endpoints, so a deep library sweep needs only one
    client rather than two. It takes a stored login, so ``auth login`` itself runs as ``app``.
    """

    app = "app"
    user = "user"


@dataclass(frozen=True, slots=True)
class AppContext:
    settings: Settings
    gateway: CatalogGateway
    library: LibraryGateway
    uow_factory: UnitOfWorkFactory
    token_store: TokenStore
    user_tokens: UserAuthenticator
    reset_stash: ResetStash
    # Shared by every use case in this run, and wired to the client that spends the budget.
    stop: StopController
    parse_reference: Callable[[str], ArtistReference] = parse_artist_ref
    decoder: PayloadDecoder = field(default_factory=SpotifyPayloadDecoder)

    @property
    def read_rates(self) -> ReadRates:
        return _read_rates(self.settings)


def _read_rates(settings: Settings) -> ReadRates:
    """Say what the gateway is set up to read with one request, for cost estimates."""
    return ReadRates(
        album_page_size=settings.scrape.album_page_size,
        batched=settings.api.allow_deprecated,
    )


def _spotify_gateway(client: SpotifyHttpClient, settings: Settings) -> SpotifyCatalogGateway:
    return SpotifyCatalogGateway(
        client,
        market=settings.scrape.market,
        album_page_size=settings.scrape.album_page_size,
        track_page_size=settings.scrape.track_page_size,
        allow_deprecated=settings.api.allow_deprecated,
        allow_undocumented=settings.api.allow_undocumented,
    )


def scrape_defaults(settings: Settings) -> ScrapeRequest:
    """Return what a stored task or a planned step takes from the configuration."""
    scrape = settings.scrape
    return ScrapeRequest(
        reference="",
        market=scrape.market,
        include_groups=scrape.album_groups,
        fetch_tracks=scrape.fetch_tracks,
        fetch_full_tracks=scrape.fetch_full_tracks,
        store_raw_payloads=scrape.store_raw_payloads,
    )


@asynccontextmanager
async def app_context(
    settings: Settings,
    *,
    auth: AuthMode = AuthMode.app,
    scopes: Sequence[str] = (),
    limits: RunLimits = NO_LIMITS,
) -> AsyncIterator[AppContext]:
    """Build the API client and database session factory, closing both on exit."""
    http = build_http_client(settings.api)
    engine = create_engine(settings.db)
    try:
        session_factory = create_session_factory(engine)
        token_store = SqlAlchemyTokenStore(session_factory, notify=settings.notify.configured)
        user_tokens = UserTokenProvider(http, settings.api, token_store, required_scopes=scopes)
        tokens: TokenProvider = (
            user_tokens
            if auth is AuthMode.user
            else ClientCredentialsTokenProvider(http, settings.api)
        )
        if auth is AuthMode.user:
            # Fail before a task row is written: a missing login or consent is not a scrape failure.
            await user_tokens.token()
        client = SpotifyHttpClient(http, tokens, settings.api)
        stop = StopController(limits, meter=client)

        def uow_factory(task_id: UUID | None = None) -> UnitOfWork:
            return SqlAlchemyUnitOfWork(session_factory, task_id=task_id)

        yield AppContext(
            settings=settings,
            gateway=_spotify_gateway(client, settings),
            library=SpotifyLibraryGateway(client, market=settings.scrape.market),
            uow_factory=uow_factory,
            token_store=token_store,
            user_tokens=user_tokens,
            reset_stash=SqlAlchemyResetStash(session_factory),
            stop=stop,
        )
    finally:
        await http.aclose()
        await engine.dispose()


@dataclass(frozen=True, slots=True)
class DiscogsContext:
    """Everything a Discogs command needs; no Spotify credentials among it."""

    settings: Settings
    gateway: DiscogsGateway
    decoder: DiscogsPayloadDecoder
    uow_factory: DiscogsUnitOfWorkFactory
    stop: StopController


@asynccontextmanager
async def discogs_context(
    settings: Settings,
    *,
    limits: RunLimits = NO_LIMITS,
    needs_token: bool = True,
) -> AsyncIterator[DiscogsContext]:
    """Build the Discogs client and database session factory, closing both on exit.

    Pass ``needs_token=False`` for work that sends no requests.
    """
    if needs_token and not settings.discogs.has_token:
        # Fail before a task row is written or reopened: Discogs answers no request without one.
        raise DiscogsAuthError(DISCOGS_NEEDS_CONFIG)
    http = build_discogs_http_client(settings.discogs)
    engine = create_engine(settings.db)
    try:
        client = DiscogsHttpClient(http, settings.discogs)
        session_factory = create_session_factory(engine)

        def uow_factory(task_id: UUID | None = None) -> SqlAlchemyDiscogsUnitOfWork:
            return SqlAlchemyDiscogsUnitOfWork(session_factory, task_id=task_id)

        yield DiscogsContext(
            settings=settings,
            gateway=DiscogsApiGateway(client),
            decoder=DiscogsPayloadReader(),
            uow_factory=uow_factory,
            stop=StopController(limits, meter=client),
        )
    finally:
        await http.aclose()
        await engine.dispose()


@dataclass(frozen=True, slots=True)
class BandcampContext:
    """Everything a Bandcamp command needs; no Spotify credentials among it."""

    settings: Settings
    fetcher: BandcampFetcher
    parser: BandcampParser
    uow_factory: BandcampUnitOfWorkFactory
    stop: StopController


@asynccontextmanager
async def bandcamp_context(
    settings: Settings,
    *,
    limits: RunLimits = NO_LIMITS,
) -> AsyncIterator[BandcampContext]:
    """Build the Bandcamp fetcher, parser and database session factory.

    The fetcher and parser come from ``infra.bandcamp.factory.open_bandcamp``, the single
    place implementations are plugged in. The HTTP client they hold is closed when the
    context exits.
    """
    engine = create_engine(settings.db)
    try:
        async with open_bandcamp(settings.bandcamp) as (fetcher, parser):
            session_factory = create_session_factory(engine)

            def uow_factory(task_id: UUID | None = None) -> SqlAlchemyBandcampUnitOfWork:
                return SqlAlchemyBandcampUnitOfWork(session_factory, task_id=task_id)

            yield BandcampContext(
                settings=settings,
                fetcher=fetcher,
                parser=parser,
                uow_factory=uow_factory,
                stop=StopController(limits, meter=fetcher),
            )
    finally:
        await engine.dispose()


@dataclass(frozen=True, slots=True)
class CatalogContext:
    """Everything a catalog command needs: the database, and no credentials of any source."""

    uow_factory: CatalogUnitOfWorkFactory
    stop: StopController


@asynccontextmanager
async def catalog_context(settings: Settings) -> AsyncIterator[CatalogContext]:
    """Build the database session factory; no HTTP client is ever created."""
    engine = create_engine(settings.db)
    try:
        session_factory = create_session_factory(engine)

        def uow_factory() -> SqlAlchemyCatalogUnitOfWork:
            return SqlAlchemyCatalogUnitOfWork(session_factory)

        yield CatalogContext(uow_factory=uow_factory, stop=StopController())
    finally:
        await engine.dispose()


@dataclass(frozen=True, slots=True)
class JobsContext:
    """The job queue: what the user does with it, and what a worker does."""

    manage: ManageJobsUseCase
    builds: CatalogBuildsUseCase
    uow_factory: JobUnitOfWorkFactory
    catalog_uow_factory: CatalogUnitOfWorkFactory
    defaults: ScrapeRequest

    def work_queue(self, worker: str) -> WorkQueue:
        """Open the queue for a worker, whose name shows on the steps it runs."""
        return WorkQueue(self.uow_factory, worker, defaults=self.defaults)

    def reparse_queue(self, worker: str) -> ReparseQueue:
        return ReparseQueue(self.uow_factory, worker)

    def build_queue(self, worker: str) -> BuildQueue:
        return BuildQueue(self.uow_factory, self.catalog_uow_factory, worker)


@asynccontextmanager
async def jobs_context(settings: Settings) -> AsyncIterator[JobsContext]:
    """Open the job queue; no HTTP client is ever created."""
    engine = create_engine(settings.db)
    try:
        session_factory = create_session_factory(engine)

        def uow_factory() -> SqlAlchemyJobUnitOfWork:
            return SqlAlchemyJobUnitOfWork(session_factory, notify=settings.notify.configured)

        def catalog_uow_factory() -> SqlAlchemyCatalogUnitOfWork:
            return SqlAlchemyCatalogUnitOfWork(session_factory)

        defaults = scrape_defaults(settings)
        yield JobsContext(
            manage=ManageJobsUseCase(
                uow_factory,
                defaults=defaults,
                allow_undocumented=settings.api.allow_undocumented,
            ),
            builds=CatalogBuildsUseCase(uow_factory, catalog_uow_factory),
            uow_factory=uow_factory,
            catalog_uow_factory=catalog_uow_factory,
            defaults=defaults,
        )
    finally:
        await engine.dispose()


@asynccontextmanager
async def notification_sender(
    settings: Settings, uow_factory: JobUnitOfWorkFactory
) -> AsyncIterator[NotificationSender | None]:
    """Open the sender of the messages to the user; none when no service is configured."""
    notify = settings.notify
    if not (notify.url and notify.secret):
        yield None
        return
    async with open_alerter(
        notify.url, notify.secret.get_secret_value(), web_url=notify.web_url or ""
    ) as messenger:
        yield NotificationSender(uow_factory, messenger)


@asynccontextmanager
async def reparse_context(settings: Settings) -> AsyncIterator[ReparseStoredUseCase]:
    """Open what reading the stored responses of all sources again takes: the database alone."""
    engine = create_engine(settings.db)
    try:
        async with open_bandcamp(settings.bandcamp) as (_, parser):
            session_factory = create_session_factory(engine)

            def spotify_uow(task_id: UUID | None = None) -> UnitOfWork:
                return SqlAlchemyUnitOfWork(session_factory, task_id=task_id)

            def discogs_uow(task_id: UUID | None = None) -> SqlAlchemyDiscogsUnitOfWork:
                return SqlAlchemyDiscogsUnitOfWork(session_factory, task_id=task_id)

            def bandcamp_uow(task_id: UUID | None = None) -> SqlAlchemyBandcampUnitOfWork:
                return SqlAlchemyBandcampUnitOfWork(session_factory, task_id=task_id)

            yield ReparseStoredUseCase(
                spotify=(spotify_uow, SpotifyPayloadDecoder()),
                discogs=(discogs_uow, DiscogsPayloadReader()),
                bandcamp=(bandcamp_uow, parser),
                count=partial(count_payloads, session_factory),
            )
    finally:
        await engine.dispose()


# To name a playlist and the user who is logged in.
_PREVIEW_SCOPES = (*LibrarySource.playlist.scopes, OWNED_ONLY_SCOPE)
# All that the goals about the library may need.
_GOAL_SCOPES = (
    *(scope for source in LibrarySource for scope in source.scopes),
    OWNED_ONLY_SCOPE,
)
# What the scans need of a login: a login without one of these calls for attention.
SCAN_SCOPES = tuple(sorted(set(_GOAL_SCOPES)))
# What the Web Playback SDK asks for, and starting playback. A login from the web client asks
# for these too; without them only the player does not work.
PLAYER_SCOPES = (
    "streaming",
    "user-modify-playback-state",
    "user-read-email",
    "user-read-private",
)
# How long the API keeps an answer to whether the catalog is behind.
_BUILD_STATUS_AGE = timedelta(seconds=30)


def _missing_variables(settings: Settings) -> dict[TaskSource, tuple[str, ...]]:
    """Name what is still to be set for each source; never what is set."""
    spotify = {
        "UYECAT_CLIENT_ID": settings.api.client_id,
        "UYECAT_CLIENT_SECRET": settings.api.client_secret.get_secret_value(),
    }
    return {
        TaskSource.spotify: tuple(name for name, value in spotify.items() if not value),
        TaskSource.discogs: () if settings.discogs.has_token else ("UYECAT_DISCOGS_TOKEN",),
    }


@asynccontextmanager
async def preview_context(settings: Settings) -> AsyncIterator[PreviewJobUseCase]:
    """Open every source for previews. What one lacks, as a login, shows in its answers."""
    engine = create_engine(settings.db)
    try:
        async with _preview(settings, create_session_factory(engine)) as preview:
            yield preview
    finally:
        await engine.dispose()


@asynccontextmanager
async def _preview(
    settings: Settings, session_factory: async_sessionmaker[AsyncSession]
) -> AsyncIterator[PreviewJobUseCase]:
    spotify_http = build_http_client(settings.api)
    discogs_http = build_discogs_http_client(settings.discogs)
    try:
        async with open_bandcamp(settings.bandcamp) as (fetcher, parser):

            def uow_factory(task_id: UUID | None = None) -> UnitOfWork:
                return SqlAlchemyUnitOfWork(session_factory, task_id=task_id)

            user_tokens = UserTokenProvider(
                spotify_http,
                settings.api,
                SqlAlchemyTokenStore(session_factory, notify=settings.notify.configured),
                required_scopes=_PREVIEW_SCOPES,
            )
            app_tokens = ClientCredentialsTokenProvider(spotify_http, settings.api)
            as_app = SpotifyHttpClient(spotify_http, app_tokens, settings.api)
            as_user = SpotifyHttpClient(spotify_http, user_tokens, settings.api)
            discogs = DiscogsHttpClient(discogs_http, settings.discogs)
            yield PreviewJobUseCase(
                {
                    TaskSource.spotify: SpotifyPreview(
                        _spotify_gateway(as_app, settings),
                        SpotifyLibraryGateway(as_user, market=settings.scrape.market),
                        uow_factory,
                        meters=(as_app, as_user),
                        parse_artist=parse_artist_ref,
                        parse_playlist=parse_playlist_ref,
                        defaults=scrape_defaults(settings),
                        rates=_read_rates(settings),
                    ),
                    TaskSource.discogs: DiscogsPreview(
                        DiscogsApiGateway(discogs),
                        meter=discogs,
                        problem="" if settings.discogs.has_token else DISCOGS_NEEDS_CONFIG,
                    ),
                    TaskSource.bandcamp: BandcampPreview(fetcher, parser),
                },
                lambda: SqlAlchemyJobUnitOfWork(session_factory, notify=settings.notify.configured),
                allow_undocumented=settings.api.allow_undocumented,
                rates={
                    TaskSource.spotify: settings.api.requests_per_second,
                    TaskSource.discogs: settings.discogs.requests_per_minute / 60,
                    TaskSource.bandcamp: settings.bandcamp.requests_per_second,
                },
            )
    finally:
        await spotify_http.aclose()
        await discogs_http.aclose()


@dataclass(frozen=True, slots=True)
class ApiContext:
    """What the HTTP API needs, open for as long as the server runs.

    Requests share one database pool and one HTTP client, with its rate limit, for each source.
    """

    manage: ManageJobsUseCase
    builds: CatalogBuildsUseCase
    reparse: ReparseRequestsUseCase
    preview: PreviewJobUseCase
    status: StatusUseCase
    catalog: BrowseCatalogUseCase
    collection: BrowseLibraryUseCase
    review: ReviewMatchesUseCase
    decide: DecideMatchUseCase
    decisions: ListDecisionsUseCase
    own: CurationUseCase
    notifications: NotificationsUseCase
    spotify: SpotifyLoginUseCase
    player: PlayerTokens
    # None without Keycloak: no access token is accepted.
    identities: IdentityVerifier | None
    database_answers: Callable[[], Awaitable[bool]]


@asynccontextmanager
async def api_context(settings: Settings) -> AsyncIterator[ApiContext]:
    """Open the resources of the API. No source and no Keycloak is asked before it has to be.

    The schema is brought up to date first, but only with ``UYECAT_DB_MIGRATION_URL`` set.
    """
    if settings.db.migration_url:
        await upgrade_database(settings.db.migration_url.get_secret_value())
    engine = create_engine(settings.db)
    try:
        session_factory = create_session_factory(engine)

        def uow_factory() -> SqlAlchemyJobUnitOfWork:
            return SqlAlchemyJobUnitOfWork(session_factory, notify=settings.notify.configured)

        def catalog_uow_factory() -> SqlAlchemyCatalogUnitOfWork:
            return SqlAlchemyCatalogUnitOfWork(session_factory)

        token_store = SqlAlchemyTokenStore(session_factory, notify=settings.notify.configured)

        async def account() -> SpotifyAccount | None:
            return await token_store.account(settings.api.client_id)

        async def rate_limits() -> Sequence[RateLimit]:
            async with SqlAlchemyUnitOfWork(session_factory) as uow:
                return await uow.quotas.rate_limits()

        async def database_answers() -> bool:
            try:
                async with asyncio.timeout(_PING_TIMEOUT), engine.connect() as connection:
                    await connection.execute(text("SELECT 1"))
            except DatabaseUnavailableError, SQLAlchemyError, OSError, TimeoutError:
                return False
            return True

        builds = CatalogBuildsUseCase(
            uow_factory, catalog_uow_factory, status_age=_BUILD_STATUS_AGE
        )

        def browse_uow_factory() -> SqlAlchemyBrowseUnitOfWork:
            return SqlAlchemyBrowseUnitOfWork(session_factory)

        def curation_uow_factory() -> SqlAlchemyCurationUnitOfWork:
            return SqlAlchemyCurationUnitOfWork(session_factory)

        status = StatusUseCase(
            uow_factory,
            builds,
            configured={
                TaskSource.spotify: settings.api.has_credentials,
                TaskSource.discogs: settings.discogs.has_token,
                TaskSource.bandcamp: True,
            },
            account=account,
            needed_scopes=SCAN_SCOPES,
            missing_variables=_missing_variables(settings),
            rate_limits=rate_limits,
        )
        async with (
            _preview(settings, session_factory) as preview,
            _spotify_login(settings, token_store, session_factory) as (login, player),
            _identities(settings.keycloak) as identities,
        ):
            yield ApiContext(
                manage=ManageJobsUseCase(
                    uow_factory,
                    defaults=scrape_defaults(settings),
                    allow_undocumented=settings.api.allow_undocumented,
                ),
                builds=builds,
                reparse=ReparseRequestsUseCase(uow_factory),
                preview=preview,
                status=status,
                catalog=BrowseCatalogUseCase(browse_uow_factory),
                collection=BrowseLibraryUseCase(browse_uow_factory),
                review=ReviewMatchesUseCase(catalog_uow_factory, discogs=True),
                decide=DecideMatchUseCase(catalog_uow_factory),
                decisions=ListDecisionsUseCase(catalog_uow_factory),
                own=CurationUseCase(curation_uow_factory),
                notifications=NotificationsUseCase(
                    uow_factory, configured=settings.notify.configured
                ),
                spotify=login,
                player=player,
                identities=identities,
                database_answers=database_answers,
            )
    finally:
        await engine.dispose()


@asynccontextmanager
async def _spotify_login(
    settings: Settings,
    tokens: SqlAlchemyTokenStore,
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[tuple[SpotifyLoginUseCase, PlayerTokens]]:
    # A person waits for the answer: give up sooner than a scan would.
    api = settings.api.model_copy(update={"max_retries": 1, "timeout": 10.0})
    http = build_http_client(api)
    try:
        login = SpotifyLoginUseCase(
            tokens,
            SqlAlchemyPendingLogins(session_factory),
            SpotifyAuthorizer(http, api, tokens),
            client_id=api.client_id,
            redirect_uri=settings.server.spotify_redirect_uri,
            scopes=SCAN_SCOPES,
            player_scopes=PLAYER_SCOPES,
        )
        yield login, SpotifyPlayerTokens(http, api, tokens, scopes=PLAYER_SCOPES)
    finally:
        await http.aclose()


@asynccontextmanager
async def _identities(settings: KeycloakSettings) -> AsyncIterator[IdentityVerifier | None]:
    if settings.issuer is None:
        yield None
        return
    async with open_keycloak(settings) as verifier:
        yield verifier
