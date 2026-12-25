"""Request ids, the access log, metrics and the Host check. No header is ever logged."""

import time
from collections.abc import Sequence
from typing import Final
from uuid import UUID, uuid4

import structlog
from starlette.datastructures import Headers, MutableHeaders
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from uyemanager.api.metrics import (
    HTTP_DURATION,
    HTTP_IN_PROGRESS,
    HTTP_REQUESTS,
)
from uyemanager.api.problems import (
    problem_response,
)

QUIET_ROUTES: Final = frozenset({"/live", "/ready", "/metrics"})


def request_id_from_header(value: str | None) -> str:
    """Accept UUID request IDs; replace all other input with a generated UUID."""
    if value is not None:
        try:
            return str(UUID(value))
        except ValueError:
            pass
    return str(uuid4())


def route_template(scope: Scope) -> str:
    """Return the matched route template, including router prefixes, for bounded labels."""
    # FastAPI's effective context retains prefixes omitted by included routers' routes.
    context = scope.get("fastapi", {}).get("effective_route_context")
    path = getattr(context, "path_format", None) or getattr(scope.get("route"), "path", None)
    return path if isinstance(path, str) else "unmatched"


class RequestMiddleware:
    """Attach request IDs, record bounded-cardinality telemetry and contain unexpected errors."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = request_id_from_header(Headers(scope=scope).get("x-request-id"))
        tokens = structlog.contextvars.bind_contextvars(request_id=request_id)
        log = structlog.get_logger(__name__)
        started = time.perf_counter()
        status = 500
        response_started = False
        HTTP_IN_PROGRESS.inc()

        async def send_with_id(message: Message) -> None:
            nonlocal status, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status = message["status"]
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = request_id
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                headers["Referrer-Policy"] = "no-referrer"
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        except Exception:
            # Log inside the request context to retain its ID and avoid a second server log.
            log.exception("unhandled error", path=scope["path"])
            if response_started:
                raise
            await problem_response(500, instance=scope["path"])(scope, receive, send_with_id)
        finally:
            route = route_template(scope)
            method = scope["method"]
            elapsed = time.perf_counter() - started
            HTTP_REQUESTS.labels(method=method, route=route, status=str(status)).inc()
            HTTP_DURATION.labels(method=method, route=route).observe(elapsed)
            HTTP_IN_PROGRESS.dec()
            if route not in QUIET_ROUTES:
                log.info(
                    "http request",
                    method=method,
                    route=route,
                    status=status,
                    duration=round(elapsed, 4),
                )
            structlog.contextvars.reset_contextvars(**tokens)


class HostMiddleware:
    """Refuse requests for unknown hosts, except `/metrics`, which is scraped by container IP."""

    def __init__(self, app: ASGIApp, *, allowed_hosts: Sequence[str]) -> None:
        self.app = app
        self.checked = TrustedHostMiddleware(app, allowed_hosts)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        scraped = scope["type"] == "http" and scope["path"] == "/metrics"
        await (self.app if scraped else self.checked)(scope, receive, send)
