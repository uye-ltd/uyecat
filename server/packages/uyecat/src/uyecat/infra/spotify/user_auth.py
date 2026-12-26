"""User authorization: Authorization Code with PKCE, backed by a persistent token store."""

import asyncio
from collections.abc import Awaitable, Callable, Coroutine, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

import httpx
import structlog

from uyecat.infra.http.client import (
    Sleep,
)
from uyecat.infra.spotify.errors import (
    SpotifyAuthError,
    SpotifyRenewalError,
)
from uyecat.infra.spotify.pkce import (
    PkceChallenge,
)
from uyecat.infra.spotify.token_endpoint import (
    request_token,
)
from uyecat.settings import (
    ApiSettings,
)

log = structlog.get_logger(__name__)

# Renew slightly before expiry so in-flight requests never race the cutoff.
_EXPIRY_MARGIN = timedelta(seconds=30)


@dataclass(frozen=True, slots=True)
class UserToken:
    client_id: str
    access_token: str
    refresh_token: str
    expires_at: datetime
    scopes: tuple[str, ...]
    obtained_at: datetime

    def is_expired(self, now: datetime, margin: timedelta = _EXPIRY_MARGIN) -> bool:
        return now >= self.expires_at - margin

    def missing(self, required: Sequence[str]) -> tuple[str, ...]:
        return tuple(sorted(set(required) - set(self.scopes)))


class TokenStore(Protocol):
    """Persistence for the user's authorization, so a later CLI run can pick it back up."""

    async def load(self, client_id: str) -> UserToken | None: ...

    async def save(self, token: UserToken) -> None: ...

    async def renew(
        self, client_id: str, change: Callable[[UserToken | None], Awaitable[UserToken]]
    ) -> UserToken:
        """Run *change* on the stored token, alone among all processes, and store its answer.

        A second caller waits, and is then given what the first has stored. When *change* raises,
        no token is stored; a store may note a ``SpotifyRenewalError``.
        """
        ...

    async def delete(self, client_id: str) -> None: ...


class UserAuthenticator(Protocol):
    """What the CLI needs from user authorization: a token, and a way to obtain one."""

    async def token(self, *, refused: str | None = None) -> str: ...

    async def exchange_code(
        self,
        code: str,
        challenge: PkceChallenge,
        redirect_uri: str,
    ) -> UserToken: ...


class UserTokenProvider:
    """Serves user access tokens, refreshing them from the stored refresh token.

    Implements the same protocol as the app-only provider, so ``SpotifyHttpClient`` is
    unaware of which kind of authorization it is carrying.
    """

    def __init__(
        self,
        http: httpx.AsyncClient,
        settings: ApiSettings,
        store: TokenStore,
        *,
        required_scopes: Sequence[str] = (),
        expiry_margin: timedelta = _EXPIRY_MARGIN,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self._http = http
        self._sleep = sleep
        self._settings = settings
        self._store = store
        self._required = tuple(required_scopes)
        # How much longer a token must last to be given out as it is.
        self._margin = expiry_margin
        self._now = now
        self._lock = asyncio.Lock()
        self._token: UserToken | None = None

    async def token(self, *, refused: str | None = None) -> str:
        return (await self.current(refused=refused)).access_token

    async def current(self, *, refused: str | None = None) -> UserToken:
        """Return the login with an access token that can be used, renewing it first if need be."""
        async with self._lock:
            current = self._token
            # A process that runs for long may hold a token older than the last login.
            if current is None or current.missing(self._required):
                current = await self._store.load(self._settings.client_id)
            if current is None:
                raise SpotifyAuthError(_login_hint("not logged in", self._required))
            self._require_scopes(current)
            if current.access_token == refused or current.is_expired(self._now(), self._margin):
                current = await _to_the_end(self._renew(current))
            self._token = current
            return current

    async def _renew(self, held: UserToken) -> UserToken:
        """Replace *held*, unless another process already has.

        Spotify rotates the refresh token, so each one may be spent once. Whoever holds the store
        spends it, and the others take the token that came back.
        """

        async def change(stored: UserToken | None) -> UserToken:
            if stored is None:
                raise SpotifyAuthError(_login_hint("not logged in", self._required))
            self._require_scopes(stored)
            renewed = stored.access_token != held.access_token
            if renewed and not stored.is_expired(self._now(), self._margin):
                return stored
            return await self._refresh(stored)

        return await self._store.renew(self._settings.client_id, change)

    def _require_scopes(self, token: UserToken) -> None:
        missing = token.missing(self._required)
        if missing:
            raise SpotifyAuthError(_login_hint(f"missing scope(s) {', '.join(missing)}", missing))

    async def _refresh(self, token: UserToken) -> UserToken:
        try:
            payload = await self._post(
                {
                    "grant_type": "refresh_token",
                    "refresh_token": token.refresh_token,
                    "client_id": self._settings.client_id,
                }
            )
        except SpotifyAuthError as exc:
            if exc.transient:
                raise
            raise SpotifyRenewalError(str(exc)) from exc
        # Spotify may rotate the refresh token; keep the old one when it does not.
        log.debug("user token refreshed")
        return replace(
            token,
            access_token=payload["access_token"],
            refresh_token=payload.get("refresh_token") or token.refresh_token,
            expires_at=self._expiry(payload),
            scopes=_scopes(payload) or token.scopes,
            obtained_at=self._now(),
        )

    async def exchange_code(
        self,
        code: str,
        challenge: PkceChallenge,
        redirect_uri: str,
    ) -> UserToken:
        """Trade an authorization code for tokens. No client secret is involved."""
        payload = await self._post(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "client_id": self._settings.client_id,
                "code_verifier": challenge.verifier,
            }
        )
        refresh_token = payload.get("refresh_token")
        if not refresh_token:
            raise SpotifyAuthError("token response carried no refresh_token")
        token = UserToken(
            client_id=self._settings.client_id,
            access_token=payload["access_token"],
            refresh_token=refresh_token,
            expires_at=self._expiry(payload),
            scopes=_scopes(payload),
            obtained_at=self._now(),
        )
        await self._store.save(token)
        self._token = token
        return token

    async def _post(self, data: dict[str, str]) -> dict[str, Any]:
        return await request_token(self._http, self._settings, data, sleep=self._sleep)

    def _expiry(self, payload: dict[str, Any]) -> datetime:
        return self._now() + timedelta(seconds=float(payload.get("expires_in", 3600)))


async def _to_the_end[T](work: Coroutine[Any, Any, T]) -> T:
    """Finish *work* even if the caller is cancelled meanwhile; the cancellation follows it.

    A renewal cut short may already have used up the stored refresh token, and the one that
    replaces it is in the answer nobody would read.
    """
    task = asyncio.create_task(work)
    cancelled: asyncio.CancelledError | None = None
    while not task.done():
        try:
            await asyncio.wait({task})
        except asyncio.CancelledError as exc:
            cancelled = exc
    if cancelled is None:
        return task.result()
    # Reading the error of the task also keeps asyncio from reporting it as never retrieved.
    raise cancelled from (None if task.cancelled() else task.exception())


def _scopes(payload: dict[str, Any]) -> tuple[str, ...]:
    raw = str(payload.get("scope") or "")
    return tuple(sorted(raw.split()))


def scope_flags(scopes: Sequence[str]) -> str:
    """Render scopes as the flags that would grant them."""
    return " ".join(f"--scope {scope}" for scope in sorted(scopes))


def _login_hint(problem: str, scopes: Sequence[str]) -> str:
    """Pair the problem with the exact command that fixes it."""
    # A login takes at least one scope, also where the command itself needs none.
    flags = scope_flags(scopes or ("user-library-read",))
    return f"{problem}; run `uyecat auth login {flags}`"
