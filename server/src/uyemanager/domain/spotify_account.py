"""The login to Spotify as the web client makes and shows it."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Protocol

from uyecat.domain.errors import (
    ScraperError,
)


class LoginFailure(StrEnum):
    not_configured = "not_configured"
    denied = "denied"
    expired = "expired"
    wrong_state = "wrong_state"
    redirect_uri = "redirect_uri"
    network = "network"
    rejected = "rejected"


class SpotifyLoginError(ScraperError):
    """A login that did not come about. The message is for the user and holds no secret."""

    def __init__(self, reason: LoginFailure, message: str) -> None:
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class SpotifyAccount:
    """What is stored of the login, without its tokens."""

    scopes: tuple[str, ...]
    # None where Spotify gave none, as after a login on the command line.
    display_name: str | None
    # None for a login stored before this was noted.
    authorized_at: datetime | None
    renewal_failed_at: datetime | None


@dataclass(frozen=True, slots=True)
class PendingLogin:
    """What is kept between sending the user to Spotify and the return."""

    state: str
    verifier: str
    user: str
    redirect_uri: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class Authorization:
    """Where to send the user, and the secrets that go with it."""

    url: str
    state: str
    verifier: str


class PlayerFailure(StrEnum):
    not_configured = "not_configured"
    not_logged_in = "not_logged_in"
    scopes_missing = "scopes_missing"
    renewal_refused = "renewal_refused"
    unreachable = "unreachable"


class SpotifyPlayerError(ScraperError):
    """No token for the player. The message is for the user and holds no secret."""

    def __init__(self, reason: PlayerFailure, message: str) -> None:
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class PlayerToken:
    """What the player of the browser gets of the login: never the refresh token."""

    access_token: str = field(repr=False)
    expires_at: datetime


class PlayerTokens(Protocol):
    async def issue(self) -> PlayerToken:
        """Return an access token, renewed first if it does not last long enough.

        Raises:
            SpotifyPlayerError: there is none to give.
        """
        ...


class AccountStore(Protocol):
    async def account(self, client_id: str) -> SpotifyAccount | None: ...

    async def set_display_name(self, client_id: str, name: str) -> None: ...

    async def delete(self, client_id: str) -> None: ...


class PendingLogins(Protocol):
    async def add(self, login: PendingLogin, *, now: datetime) -> None:
        """Keep *login*, and drop those that have run out."""
        ...

    async def take(self, state: str, user: str) -> PendingLogin | None:
        """Return the login of *user* with *state* and forget it: only one caller gets it."""
        ...


class Authorizer(Protocol):
    def authorization(self, redirect_uri: str, scopes: Sequence[str]) -> Authorization: ...

    async def exchange(self, code: str, verifier: str, redirect_uri: str) -> str | None:
        """Trade the code for tokens, store them and return the display name, if one is told.

        Raises:
            SpotifyLoginError: nothing was stored.
        """
        ...
