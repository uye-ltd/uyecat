"""Stands in for uye-gate, and only when ``UYECAT_API_DEV_USER`` is set."""

import re
from typing import Final
from urllib.parse import unquote

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse, Response

from uyemanager.api.dependencies import (
    DEV_COOKIE,
    DEV_COOKIE_VALUE,
    refuse_cross_site,
)

MAX_NEXT_LENGTH: Final = 2048
MAX_DECODING_ROUNDS: Final = 5
NO_STORE: Final = {"Cache-Control": "no-store"}

# Browsers read a backslash as a slash and drop control characters.
FORBIDDEN: Final = re.compile(r"[\\\x00-\x20\x7f-\xa0\u2028\u2029]")
FORBIDDEN_DECODED: Final = re.compile(r"[\\\x00-\x1f\x7f]")

router = APIRouter(prefix="/auth", include_in_schema=False)


def safe_next(value: str | None) -> str:
    """Return a path within the site to open after login; anything doubtful becomes `/`."""
    if not value or len(value) > MAX_NEXT_LENGTH or FORBIDDEN.search(value):
        return "/"

    # An encoded space or URL in the query is ordinary, so only the path is decoded.
    path = re.split(r"[?#]", value, maxsplit=1)[0]
    for _ in range(MAX_DECODING_ROUNDS):
        if not path.startswith("/") or "//" in path or FORBIDDEN_DECODED.search(path):
            return "/"
        decoded = unquote(path)
        if decoded == path:
            return "/" if f"{path}/".startswith("/auth/") else value
        path = decoded
    return "/"


@router.get("/login")
@router.get("/register")
async def login(request: Request) -> Response:
    """Sign the demo user in and return to `next`."""
    response = RedirectResponse(safe_next(request.query_params.get("next")), 303, NO_STORE)
    response.set_cookie(DEV_COOKIE, DEV_COOKIE_VALUE, httponly=True, samesite="lax")
    return response


@router.post("/logout", status_code=204)
async def logout(request: Request) -> Response:
    """Sign the demo user out."""
    refuse_cross_site(request)
    response = Response(status_code=204, headers=NO_STORE)
    response.delete_cookie(DEV_COOKIE, httponly=True, samesite="lax")
    return response
