"""RFC 9457 problem details, the body of every error response."""

from collections.abc import Mapping
from datetime import datetime
from http import HTTPStatus
from typing import Any, Final, TypedDict, Unpack

import structlog
from pydantic import BaseModel
from starlette.responses import JSONResponse

PROBLEM_MEDIA_TYPE: Final = "application/problem+json"


class Problem(BaseModel):
    """RFC 9457 problem details returned for every error response."""

    type: str = "about:blank"
    title: str
    status: int
    detail: str | None = None
    code: str | None = None
    instance: str | None = None
    request_id: str | None = None
    errors: list[dict[str, Any]] | None = None
    # When a source that refuses requests answers again.
    retry_at: datetime | None = None


class ProblemFields(TypedDict, total=False):
    """Optional members of a problem body."""

    type: str
    detail: str | None
    code: str | None
    instance: str | None
    errors: list[dict[str, Any]] | None
    retry_at: datetime | None


def problem_response(
    status: int,
    *,
    headers: Mapping[str, str] | None = None,
    **fields: Unpack[ProblemFields],
) -> JSONResponse:
    """Build a problem response that carries the current request ID."""
    request_id = structlog.contextvars.get_contextvars().get("request_id")
    problem = Problem(
        title=HTTPStatus(status).phrase, status=status, request_id=request_id, **fields
    )
    return JSONResponse(
        problem.model_dump(mode="json", exclude_none=True),
        status_code=status,
        headers=headers,
        media_type=PROBLEM_MEDIA_TYPE,
    )
