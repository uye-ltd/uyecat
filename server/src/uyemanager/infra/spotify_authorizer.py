"""The login to Spotify itself: the consent URL, the exchange of the code, the name of the user."""

from collections.abc import Sequence

import httpx
import structlog

from uyecat.infra.spotify.errors import (
    SpotifyAuthError,
)
from uyecat.infra.spotify.pkce import (
    PkceChallenge,
    authorize_url,
    generate_challenge,
)
from uyecat.infra.spotify.user_auth import (
    TokenStore,
    UserTokenProvider,
)
from uyecat.settings import (
    ApiSettings,
)
from uyemanager.domain.spotify_account import (
    Authorization,
    LoginFailure,
    SpotifyLoginError,
)

log = structlog.get_logger(__name__)

_NAME_LENGTH = 200


class SpotifyAuthorizer:
    def __init__(self, http: httpx.AsyncClient, settings: ApiSettings, store: TokenStore) -> None:
        self._http = http
        self._settings = settings
        self._store = store

    def authorization(self, redirect_uri: str, scopes: Sequence[str]) -> Authorization:
        challenge = generate_challenge()
        url = authorize_url(self._settings.client_id, redirect_uri, list(scopes), challenge)
        return Authorization(url, challenge.state, challenge.verifier)

    async def exchange(self, code: str, verifier: str, redirect_uri: str) -> str | None:
        tokens = UserTokenProvider(self._http, self._settings, self._store)
        try:
            token = await tokens.exchange_code(
                code, PkceChallenge(verifier=verifier, challenge="", state=""), redirect_uri
            )
        except SpotifyAuthError as exc:
            raise _failure(exc, redirect_uri) from exc
        return await self._name(token.access_token)

    async def _name(self, access_token: str) -> str | None:
        """Ask who has logged in. The login stands also when Spotify does not say."""
        try:
            response = await self._http.get(
                f"{self._settings.base_url}/me",
                headers={"Authorization": f"Bearer {access_token}"},
            )
            response.raise_for_status()
            name = response.json()["display_name"]
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            log.warning("no display name", reason=type(exc).__name__)
            return None
        return name[:_NAME_LENGTH] if isinstance(name, str) else None


def _failure(exc: SpotifyAuthError, redirect_uri: str) -> SpotifyLoginError:
    if exc.transient:
        return SpotifyLoginError(
            LoginFailure.network, "Spotify could not be reached. Start the login again."
        )
    if "redirect" in str(exc).lower():
        return SpotifyLoginError(
            LoginFailure.redirect_uri,
            f"Spotify refused the return address. In the Spotify developer dashboard, add exactly "
            f"{redirect_uri} under Redirect URIs of the app.",
        )
    return SpotifyLoginError(LoginFailure.rejected, f"Spotify rejected the login: {exc}")
