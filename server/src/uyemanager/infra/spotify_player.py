"""The access token of the stored login, for the Web Playback SDK in the browser.

It is the token the scans use too, renewed under the same row lock. The browser gets it and its
expiry, nothing else of the login.
"""

from collections.abc import Sequence
from datetime import timedelta
from typing import Final

import httpx

from uyecat.infra.spotify.errors import (
    SpotifyAuthError,
    SpotifyRenewalError,
)
from uyecat.infra.spotify.user_auth import (
    TokenStore,
    UserTokenProvider,
)
from uyecat.settings import (
    ApiSettings,
)
from uyemanager.domain.spotify_account import (
    PlayerFailure,
    PlayerToken,
    SpotifyPlayerError,
)

# The browser keeps a token until shortly before it runs out, so it gets one that lasts a while.
_MARGIN: Final = timedelta(minutes=5)
_NOT_LOGGED_IN: Final = "Not logged in to Spotify. Log in on the Settings page."


class SpotifyPlayerTokens:
    def __init__(
        self,
        http: httpx.AsyncClient,
        settings: ApiSettings,
        store: TokenStore,
        *,
        scopes: Sequence[str],
    ) -> None:
        self._http = http
        self._settings = settings
        self._store = store
        self._scopes = tuple(scopes)

    async def issue(self) -> PlayerToken:
        if not self._settings.client_id:
            raise SpotifyPlayerError(
                PlayerFailure.not_configured, "Set UYECAT_CLIENT_ID on the server first."
            )
        stored = await self._store.load(self._settings.client_id)
        if stored is None:
            raise SpotifyPlayerError(PlayerFailure.not_logged_in, _NOT_LOGGED_IN)
        if stored.missing(self._scopes):
            raise SpotifyPlayerError(
                PlayerFailure.scopes_missing,
                "The Spotify login does not allow playing. Log in again on the Settings page.",
            )
        # A provider of its own for each request: a logout takes effect at once.
        tokens = UserTokenProvider(self._http, self._settings, self._store, expiry_margin=_MARGIN)
        try:
            token = await tokens.current()
        except SpotifyRenewalError as exc:
            raise SpotifyPlayerError(
                PlayerFailure.renewal_refused,
                "Spotify refused to renew the login. Log in again on the Settings page.",
            ) from exc
        except SpotifyAuthError as exc:
            if exc.transient:
                raise SpotifyPlayerError(
                    PlayerFailure.unreachable, "Spotify could not be reached. Try again."
                ) from exc
            # The login was removed meanwhile.
            raise SpotifyPlayerError(PlayerFailure.not_logged_in, _NOT_LOGGED_IN) from exc
        return PlayerToken(token.access_token, token.expires_at)
