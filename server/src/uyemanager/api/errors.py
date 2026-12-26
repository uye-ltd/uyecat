"""The one place where errors become HTTP statuses."""

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from http import HTTPStatus
from typing import Any, Final

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException
from starlette.responses import Response

from uyecat.domain.errors import (
    ArtistNotFoundError,
    BandcampNotFoundError,
    CatalogBusyError,
    CatalogUnavailableError,
    DatabaseUnavailableError,
    InvalidArtistRefError,
    InvalidBandcampUrlError,
    InvalidSourceKeyError,
    NotAuthorizedError,
    QuotaExhaustedError,
    ScraperError,
    UnknownSourceKeyError,
)
from uyemanager.api.problems import (
    PROBLEM_MEDIA_TYPE,
    Problem,
    problem_response,
)
from uyemanager.domain.browse import (
    EntryNotFoundError,
    InvalidCursorError,
)
from uyemanager.domain.curation import (
    InvalidTagError,
)
from uyemanager.domain.spotify_account import (
    LoginFailure,
    PlayerFailure,
    SpotifyLoginError,
    SpotifyPlayerError,
)
from uyemanager.infra.keycloak import (
    IdentityUnavailableError,
)
from uyemanager.jobs.models import (
    InvalidJobError,
    JobNotFoundError,
    JobStateError,
    SourceBusyError,
)
from uyemanager.jobs.outbox import (
    NotificationsOffError,
)
from uyemanager.jobs.settings import (
    InvalidSettingError,
)


class AccessError(Exception):
    """The request may not be made by who makes it."""

    def __init__(self, status: HTTPStatus, code: str, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.code = code


@dataclass(frozen=True, slots=True)
class _Mapped:
    status: int
    code: str
    # Set where a client has to tell the problem apart to help the user.
    type: str = "about:blank"


_NOT_FOUND = _Mapped(404, "not_found")
_INVALID = _Mapped(422, "invalid")
_CONFLICT = _Mapped(409, "conflict")

_ERRORS: Final[Mapping[type[ScraperError], _Mapped]] = {
    JobNotFoundError: _NOT_FOUND,
    NotificationsOffError: _CONFLICT,
    ArtistNotFoundError: _NOT_FOUND,
    BandcampNotFoundError: _NOT_FOUND,
    UnknownSourceKeyError: _NOT_FOUND,
    EntryNotFoundError: _NOT_FOUND,
    InvalidCursorError: _INVALID,
    InvalidTagError: _INVALID,
    InvalidJobError: _INVALID,
    InvalidSettingError: _INVALID,
    InvalidArtistRefError: _INVALID,
    InvalidBandcampUrlError: _INVALID,
    InvalidSourceKeyError: _INVALID,
    JobStateError: _CONFLICT,
    SourceBusyError: _CONFLICT,
    CatalogBusyError: _CONFLICT,
    QuotaExhaustedError: _Mapped(503, "source_quota", "urn:uyecat:problem:source-quota"),
    # Not 401: it is not the user of this API who has to log in.
    NotAuthorizedError: _Mapped(
        409, "source_not_authorized", "urn:uyecat:problem:source-not-authorized"
    ),
    CatalogUnavailableError: _Mapped(503, "source_unavailable"),
    DatabaseUnavailableError: _Mapped(503, "database_unavailable"),
    IdentityUnavailableError: _Mapped(503, "identity_unavailable"),
}


def problem_responses(*statuses: int) -> dict[int | str, dict[str, Any]]:
    """Document error statuses as problem details in OpenAPI."""
    content = {PROBLEM_MEDIA_TYPE: {"schema": {"$ref": "#/components/schemas/Problem"}}}
    return {
        status: {"model": Problem, "description": HTTPStatus(status).phrase, "content": content}
        for status in statuses
    }


async def _domain_error(request: Request, exc: Exception) -> Response:
    if isinstance(exc, SpotifyLoginError):
        network = exc.reason is LoginFailure.network
        return problem_response(
            503 if network else 409,
            code=f"spotify_login_{exc.reason}",
            detail=str(exc),
            instance=request.url.path,
        )
    if isinstance(exc, SpotifyPlayerError):
        unreachable = exc.reason is PlayerFailure.unreachable
        return problem_response(
            503 if unreachable else 409,
            code=f"spotify_player_{exc.reason}",
            detail=str(exc),
            instance=request.url.path,
        )
    mapped = next((_ERRORS[cls] for cls in type(exc).__mro__ if cls in _ERRORS), None)
    if mapped is None:
        # Not one a request is meant to meet; the middleware logs it and answers 500.
        raise exc
    retry_at, headers = None, None
    if isinstance(exc, QuotaExhaustedError):
        retry_at = exc.resets_at
        wait = max(0, math.ceil((retry_at - datetime.now(UTC)).total_seconds()))
        headers = {"Retry-After": str(wait)}
    return problem_response(
        mapped.status,
        type=mapped.type,
        code=mapped.code,
        detail=str(exc),
        instance=request.url.path,
        retry_at=retry_at,
        headers=headers,
    )


async def _access_error(request: Request, exc: Exception) -> Response:
    assert isinstance(exc, AccessError)
    return problem_response(
        exc.status,
        code=exc.code,
        detail=str(exc),
        instance=request.url.path,
        headers={"WWW-Authenticate": "Bearer"} if exc.status == HTTPStatus.UNAUTHORIZED else None,
    )


async def _http_error(request: Request, exc: Exception) -> Response:
    assert isinstance(exc, HTTPException)
    return problem_response(
        exc.status_code, detail=exc.detail, instance=request.url.path, headers=exc.headers
    )


async def _validation_error(request: Request, exc: Exception) -> Response:
    assert isinstance(exc, RequestValidationError)
    # The input stays out: it may be a secret, or text that no JSON response can carry.
    errors = [{key: error[key] for key in ("type", "loc", "msg")} for error in exc.errors()]
    return problem_response(
        422,
        code="invalid",
        detail="request validation failed",
        instance=request.url.path,
        errors=errors,
    )


def register_error_handlers(application: FastAPI) -> None:
    application.add_exception_handler(ScraperError, _domain_error)
    application.add_exception_handler(AccessError, _access_error)
    application.add_exception_handler(HTTPException, _http_error)
    application.add_exception_handler(RequestValidationError, _validation_error)
