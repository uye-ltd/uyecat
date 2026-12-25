"""Composition root: wires infrastructure adapters for the CLI commands."""

from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from enum import StrEnum
from uuid import UUID

from uyecat.app.estimates import (
    ReadRates,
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
from uyecat.domain.models import (
    ArtistReference,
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
)
from uyecat.infra.spotify.user_auth import (
    TokenStore,
    UserAuthenticator,
    UserTokenProvider,
)
from uyemanager.core.settings import (
    Settings,
)
from uyemanager.domain.catalog_ports import (
    CatalogUnitOfWorkFactory,
)
from uyemanager.domain.ports import (
    ResetStash,
)
from uyemanager.infra.db.bandcamp.uow import (
    SqlAlchemyBandcampUnitOfWork,
)
from uyemanager.infra.db.catalog.uow import (
    SqlAlchemyCatalogUnitOfWork,
)
from uyemanager.infra.db.discogs.uow import (
    SqlAlchemyDiscogsUnitOfWork,
)
from uyemanager.infra.db.engine import (
    create_engine,
    create_session_factory,
)
from uyemanager.infra.db.reset_stash import (
    SqlAlchemyResetStash,
)
from uyemanager.infra.db.token_store import (
    SqlAlchemyTokenStore,
)
from uyemanager.infra.db.uow import (
    SqlAlchemyUnitOfWork,
)

__all__ = [
    "AppContext",
    "AuthMode",
    "BandcampContext",
    "CatalogContext",
    "DiscogsContext",
    "app_context",
    "bandcamp_context",
    "catalog_context",
    "discogs_context",
]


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
        """What the gateway is set up to read with one request, for cost estimates."""
        return ReadRates(
            album_page_size=self.settings.scrape.album_page_size,
            batched=self.settings.api.allow_deprecated,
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
        token_store = SqlAlchemyTokenStore(session_factory)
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
            gateway=SpotifyCatalogGateway(
                client,
                market=settings.scrape.market,
                album_page_size=settings.scrape.album_page_size,
                track_page_size=settings.scrape.track_page_size,
                allow_deprecated=settings.api.allow_deprecated,
                allow_undocumented=settings.api.allow_undocumented,
            ),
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
