"""The application factory."""

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from importlib.metadata import version

import structlog
from fastapi import FastAPI
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import Response
from fastapi.routing import APIRoute
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from uyemanager.api.dev_auth import (
    router as dev_auth_router,
)
from uyemanager.api.errors import (
    register_error_handlers,
)
from uyemanager.api.health import (
    router as health_router,
)
from uyemanager.api.middleware import (
    HostMiddleware,
    RequestMiddleware,
)
from uyemanager.api.v1 import (
    router as v1_router,
)
from uyemanager.core.container import (
    ApiContext,
    api_context,
)
from uyemanager.core.settings import (
    Settings,
    get_settings,
)

type OpenContext = Callable[[Settings], AbstractAsyncContextManager[ApiContext]]


def operation_id(route: APIRoute) -> str:
    """Generate stable OpenAPI operation IDs such as `jobs-show`."""
    return f"{route.tags[0]}-{route.name}" if route.tags else route.name


def create_app(
    settings: Settings | None = None, open_context: OpenContext = api_context
) -> FastAPI:
    """Build an application with settings and resources of its own."""
    config = settings if settings is not None else get_settings()
    server = config.server
    docs = server.environment != "production"

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        log = structlog.get_logger(__name__)
        if config.keycloak.issuer is None and server.dev_user is None:
            log.warning("no login is configured: every request to the API will be refused")
        async with open_context(config) as context:
            application.state.context = context
            log.info("api started", environment=server.environment)
            yield
        log.info("api stopped")

    application = FastAPI(
        title="uyecat",
        version=version("uyemanager"),
        lifespan=lifespan,
        generate_unique_id_function=operation_id,
        docs_url="/docs" if docs else None,
        redoc_url=None,
        openapi_url="/openapi.json" if docs else None,
    )
    application.state.settings = config

    hosts = sorted(set(server.allowed_hosts) | {"localhost", "127.0.0.1"})
    application.add_middleware(HostMiddleware, allowed_hosts=hosts)
    application.add_middleware(GZipMiddleware, minimum_size=1000)
    application.add_middleware(RequestMiddleware)

    register_error_handlers(application)
    application.include_router(health_router)
    application.include_router(v1_router)
    if server.dev_user is not None:
        application.include_router(dev_auth_router)

    @application.get("/metrics", include_in_schema=False)
    async def metrics() -> Response:
        """Serve Prometheus metrics on the internal application port."""
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    return application
