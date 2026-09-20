import asyncio
import base64
from collections.abc import Callable
from time import monotonic

import httpx
import structlog

from spotify_scraper.core.settings import ApiSettings
from spotify_scraper.infrastructure.spotify.errors import SpotifyAuthError

log = structlog.get_logger(__name__)

# Renew slightly before expiry so in-flight requests never race the cutoff.
_EXPIRY_MARGIN_SECONDS = 30.0


class ClientCredentialsTokenProvider:
    """Issues and caches app-only access tokens via the Client Credentials flow.

    The catalog endpoints this scraper uses expose public data only, so no user
    authorization (and therefore no scopes or refresh tokens) is involved.
    """

    def __init__(
        self,
        http: httpx.AsyncClient,
        settings: ApiSettings,
        *,
        time_source: Callable[[], float] = monotonic,
    ) -> None:
        self._http = http
        self._settings = settings
        self._time = time_source
        self._lock = asyncio.Lock()
        self._token: str | None = None
        self._expires_at = 0.0

    async def token(self, *, force_refresh: bool = False) -> str:
        async with self._lock:
            if force_refresh or self._is_expired():
                await self._request_token()
            if self._token is None:
                raise SpotifyAuthError("no access token available")
            return self._token

    def _is_expired(self) -> bool:
        return self._token is None or self._time() >= self._expires_at

    async def _request_token(self) -> None:
        if not self._settings.has_credentials:
            raise SpotifyAuthError(
                "Spotify credentials are missing; set SPOTIFY_SCRAPER_CLIENT_ID and "
                "SPOTIFY_SCRAPER_CLIENT_SECRET"
            )
        secret = self._settings.client_secret.get_secret_value()
        basic = base64.b64encode(f"{self._settings.client_id}:{secret}".encode()).decode()
        try:
            response = await self._http.post(
                self._settings.token_url,
                data={"grant_type": "client_credentials"},
                headers={"Authorization": f"Basic {basic}"},
            )
        except httpx.HTTPError as exc:
            raise SpotifyAuthError(f"token request failed: {exc}") from exc

        if response.status_code != httpx.codes.OK:
            raise SpotifyAuthError(f"token request rejected with {response.status_code}")

        payload = response.json()
        token = payload.get("access_token")
        if not token:
            raise SpotifyAuthError("token response contained no access_token")

        expires_in = float(payload.get("expires_in", 3600))
        self._token = str(token)
        self._expires_at = self._time() + max(0.0, expires_in - _EXPIRY_MARGIN_SECONDS)
        log.debug("spotify token acquired", expires_in=expires_in)
