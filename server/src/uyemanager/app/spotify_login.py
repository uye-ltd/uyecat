"""Logging in to Spotify from the web client: Authorization Code with PKCE.

The browser goes to Spotify and returns to a page of the client, which hands code and state to
``finish``. The verifier stays here all the while.
"""

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final

from uyemanager.domain.spotify_account import (
    AccountStore,
    Authorizer,
    LoginFailure,
    PendingLogin,
    PendingLogins,
    SpotifyAccount,
    SpotifyLoginError,
)

# As long as Spotify keeps a code.
LOGIN_LASTS: Final = timedelta(minutes=10)
# The error codes of OAuth; anything else in the address is not worth repeating.
_ERROR_CODE: Final = re.compile(r"[a-z_]{1,50}")


@dataclass(frozen=True, slots=True)
class LoginOverview:
    # Why the web client cannot offer a login: the variables that are still to be set.
    missing_variables: tuple[str, ...]
    redirect_uri: str | None
    account: SpotifyAccount | None
    # Of those the scans need.
    missing_scopes: tuple[str, ...]
    # Of those only the player needs; a login without them still serves the scans.
    missing_player_scopes: tuple[str, ...]


class SpotifyLoginUseCase:
    def __init__(
        self,
        accounts: AccountStore,
        pending: PendingLogins,
        authorizer: Authorizer,
        *,
        client_id: str,
        redirect_uri: str | None,
        scopes: Sequence[str],
        player_scopes: Sequence[str] = (),
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._accounts = accounts
        self._pending = pending
        self._authorizer = authorizer
        self._client_id = client_id
        self._redirect_uri = redirect_uri
        self._scopes = tuple(scopes)
        self._player_scopes = tuple(player_scopes)
        self._clock = clock

    async def show(self) -> LoginOverview:
        account = await self._accounts.account(self._client_id)
        granted = account.scopes if account else ()
        missing = tuple(scope for scope in self._scopes if scope not in granted)
        # Without a login there is nothing to tell apart; one that lacks a scope of the scans
        # says so there.
        player = self._player_scopes if account else ()
        return LoginOverview(
            missing_variables=self._missing_variables(),
            redirect_uri=self._redirect_uri,
            account=account,
            missing_scopes=missing,
            missing_player_scopes=tuple(s for s in player if s not in (*granted, *missing)),
        )

    async def start(self, user: str) -> str:
        """Return the address of Spotify to send *user* to."""
        redirect_uri = self._configured()
        account = await self._accounts.account(self._client_id)
        # Nothing that was granted before is lost by logging in again.
        granted = account.scopes if account else ()
        scopes = sorted({*self._scopes, *self._player_scopes, *granted})
        authorization = self._authorizer.authorization(redirect_uri, scopes)
        now = self._clock()
        await self._pending.add(
            PendingLogin(
                authorization.state,
                authorization.verifier,
                user,
                redirect_uri,
                now + LOGIN_LASTS,
            ),
            now=now,
        )
        return authorization.url

    async def finish(
        self, user: str, state: str, *, code: str | None, error: str | None = None
    ) -> None:
        """Take what Spotify sent back. A state serves once, whatever came with it."""
        self._configured()
        login = await self._pending.take(state, user)
        if login is None:
            raise SpotifyLoginError(
                LoginFailure.wrong_state,
                "This login was not started here, or has been finished already. Start it again.",
            )
        if login.expires_at <= self._clock():
            raise SpotifyLoginError(LoginFailure.expired, "The login took too long. Start again.")
        if error == "access_denied":
            raise SpotifyLoginError(
                LoginFailure.denied, "You did not allow the access, so nothing was stored."
            )
        if error or not code:
            said = f": {error}" if error and _ERROR_CODE.fullmatch(error) else ""
            raise SpotifyLoginError(LoginFailure.rejected, f"Spotify did not log you in{said}.")
        name = await self._authorizer.exchange(code, login.verifier, login.redirect_uri)
        if name:
            await self._accounts.set_display_name(self._client_id, name)

    async def forget(self) -> None:
        """Log out. The tokens are deleted; Spotify keeps the consent until it is removed there."""
        await self._accounts.delete(self._client_id)

    def _missing_variables(self) -> tuple[str, ...]:
        needed = {
            "UYECAT_CLIENT_ID": self._client_id,
            "UYECAT_API_SPOTIFY_REDIRECT_URI": self._redirect_uri,
        }
        return tuple(name for name, value in needed.items() if not value)

    def _configured(self) -> str:
        if missing := self._missing_variables():
            raise SpotifyLoginError(
                LoginFailure.not_configured, f"Set {' and '.join(missing)} on the server first."
            )
        assert self._redirect_uri is not None
        return self._redirect_uri
