"""User authorization: Authorization Code with PKCE, backed by a persistent token store."""

import asyncio
from collections.abc import Callable, Coroutine, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

import httpx
import structlog

from uyecat.core.settings import ApiSettings
from uyecat.infra.http.client import Sleep
from uyecat.infra.spotify.errors import SpotifyAuthError
from uyecat.infra.spotify.pkce import PkceChallenge
from uyecat.infra.spotify.token_endpoint import request_token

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

    def is_expired(self, now: datetime) -> bool:
        return now >= self.expires_at - _EXPIRY_MARGIN

    def missing(self, required: Sequence[str]) -> tuple[str, ...]:
        return tuple(sorted(set(required) - set(self.scopes)))


class TokenStore(Protocol):
    """Persistence for the user's authorization, so a later CLI run can pick it back up."""

    async def load(self, client_id: str) -> UserToken | None: ...

    async def save(self, token: UserToken) -> None: ...

    async def delete(self, client_id: str) -> None: ...

    async def load_all(self) -> list[UserToken]: ...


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
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self._http = http
        self._sleep = sleep
        self._settings = settings
        self._store = store
        self._required = tuple(required_scopes)
        self._now = now
        self._lock = asyncio.Lock()
        self._token: UserToken | None = None

    async def token(self, *, refused: str | None = None) -> str:
        async with self._lock:
            current = self._token or await self._store.load(self._settings.client_id)
            if current is None:
                raise SpotifyAuthError(_login_hint("not logged in", self._required))
            self._require_scopes(current)
            if current.access_token == refused or current.is_expired(self._now()):
                current = await _to_the_end(self._renew(current))
            self._token = current
            return current.access_token

    async def _renew(self, held: UserToken) -> UserToken:
        """Replace *held*, minding that another process may already have done so.

        Spotify rotates the refresh token, so the one held here stops working as soon as
        somebody else uses it.
        """
        newer = await self._newer_than(held)
        if newer is not None and not newer.is_expired(self._now()):
            return newer
        latest = newer or held
        try:
            return await self.refresh(latest)
        except SpotifyAuthError as exc:
            # The other process may have rotated between our read and our request.
            newer = await self._newer_than(latest) if "invalid_grant" in str(exc) else None
            if newer is None:
                raise
            return await self.refresh(newer) if newer.is_expired(self._now()) else newer

    async def _newer_than(self, token: UserToken) -> UserToken | None:
        stored = await self._store.load(self._settings.client_id)
        if stored is None or stored.obtained_at <= token.obtained_at:
            return None
        self._require_scopes(stored)
        return stored

    def _require_scopes(self, token: UserToken) -> None:
        missing = token.missing(self._required)
        if missing:
            raise SpotifyAuthError(_login_hint(f"missing scope(s) {', '.join(missing)}", missing))

    async def refresh(self, token: UserToken) -> UserToken:
        payload = await self._post(
            {
                "grant_type": "refresh_token",
                "refresh_token": token.refresh_token,
                "client_id": self._settings.client_id,
            }
        )
        # Spotify may rotate the refresh token; keep the old one when it does not.
        refreshed = replace(
            token,
            access_token=payload["access_token"],
            refresh_token=payload.get("refresh_token") or token.refresh_token,
            expires_at=self._expiry(payload),
            scopes=_scopes(payload) or token.scopes,
            obtained_at=self._now(),
        )
        await self._store.save(refreshed)
        log.debug("user token refreshed")
        return refreshed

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
