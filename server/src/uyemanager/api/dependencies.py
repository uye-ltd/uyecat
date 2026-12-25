"""What routes take from the running application, and who is calling."""

from http import HTTPStatus
from typing import Annotated, Final

from fastapi import Depends, Request
from fastapi.security.utils import get_authorization_scheme_param

from uyemanager.api.errors import (
    AccessError,
)
from uyemanager.core.container import (
    ApiContext,
)
from uyemanager.core.settings import (
    Settings,
)
from uyemanager.infra.keycloak import (
    Identity,
)

# The client role that opens the API. There is only one.
EDITOR_ROLE: Final = "editor"
DEV_COOKIE: Final = "uyecat_dev_session"
DEV_COOKIE_VALUE: Final = "demo"
SAFE_METHODS: Final = frozenset({"GET", "HEAD", "OPTIONS"})


def get_context(request: Request) -> ApiContext:
    context: ApiContext = request.app.state.context
    return context


def get_app_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


Context = Annotated[ApiContext, Depends(get_context)]


def refuse_cross_site(request: Request) -> None:
    """Refuse a change that a browser sends for another site, as uye-gate does."""
    fetch_site = request.headers.get("sec-fetch-site", "same-origin")
    if request.method not in SAFE_METHODS and fetch_site not in ("same-origin", "none"):
        raise AccessError(HTTPStatus.FORBIDDEN, "cross_site", "cross-site requests are not allowed")


async def get_identity(
    request: Request,
    context: Context,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> Identity:
    """Return who the request is from: a token of uye-gate, or the local demo cookie."""
    dev_user = settings.server.dev_user
    if dev_user is not None and request.cookies.get(DEV_COOKIE) == DEV_COOKIE_VALUE:
        refuse_cross_site(request)
        return Identity(f"dev:{dev_user.lower()}", dev_user, frozenset({EDITOR_ROLE}))

    scheme, token = get_authorization_scheme_param(request.headers.get("authorization"))
    if scheme.lower() == "bearer" and token and context.identities is not None:
        identity = await context.identities.verify(token)
        if identity is not None:
            return identity
    raise AccessError(HTTPStatus.UNAUTHORIZED, "login_required", "log in to continue")


async def get_editor(identity: Annotated[Identity, Depends(get_identity)]) -> Identity:
    """Return the caller, who must have the role."""
    if EDITOR_ROLE not in identity.roles:
        raise AccessError(HTTPStatus.FORBIDDEN, "editor_required", "only editors may do this")
    return identity


Editor = Annotated[Identity, Depends(get_editor)]
