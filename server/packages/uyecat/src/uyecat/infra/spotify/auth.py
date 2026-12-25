import asyncio
import base64
from collections.abc import Callable
from time import monotonic

import httpx
import structlog

from uyecat.infra.http.client import (
    Sleep,
)
from uyecat.infra.spotify.errors import (
    SpotifyAuthError,
)
from uyecat.infra.spotify.token_endpoint import (
    request_token,
)
from uyecat.settings import (
    ApiSettings,
)

log = structlog.get_logger(__name__)

# Renew slightly before expiry so in-flight requests never race the cutoff.
_EXPIRY_MARGIN_SECONDS = 30.0


class ClientCredentialsTokenProvider:
    """Issues and caches app-only access tokens via the Client Credentials flow.

    Enough for the catalog endpoints, which expose public data: no user authorization, scopes
    or refresh tokens. The `/me` endpoints need `UserTokenProvider`.
    """

    def __init__(
        self,
        http: httpx.AsyncClient,
        settings: ApiSettings,
        *,
        time_source: Callable[[], float] = monotonic,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self._http = http
        self._settings = settings
        self._time = time_source
        self._sleep = sleep
        self._lock = asyncio.Lock()
        self._token: str | None = None
        self._expires_at = 0.0

    async def token(self, *, refused: str | None = None) -> str:
        async with self._lock:
            if self._is_expired() or self._token == refused:
                await self._request_token()
            if self._token is None:
                raise SpotifyAuthError("no access token available")
            return self._token

    def _is_expired(self) -> bool:
        return self._token is None or self._time() >= self._expires_at

    async def _request_token(self) -> None:
        if not self._settings.has_credentials:
            raise SpotifyAuthError(
                "Spotify credentials are missing; set UYECAT_CLIENT_ID and UYECAT_CLIENT_SECRET"
            )
        secret = self._settings.client_secret.get_secret_value()
        basic = base64.b64encode(f"{self._settings.client_id}:{secret}".encode()).decode()
        payload = await request_token(
            self._http,
            self._settings,
            {"grant_type": "client_credentials"},
            headers={"Authorization": f"Basic {basic}"},
            sleep=self._sleep,
        )
        expires_in = float(payload.get("expires_in", 3600))
        self._token = str(payload["access_token"])
        self._expires_at = self._time() + max(0.0, expires_in - _EXPIRY_MARGIN_SECONDS)
        log.debug("spotify token acquired", expires_in=expires_in)
