"""The stored login and the logins under way, in memory."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime

from uyecat.infra.spotify.user_auth import (
    UserToken,
)
from uyemanager.domain.spotify_account import (
    PendingLogin,
    SpotifyAccount,
)

REDIRECT_URI = "https://cat.example.test/spotify/callback"


@dataclass
class FakeSpotifyStore:
    token: UserToken | None = None
    display_name: str | None = None

    async def load(self, client_id: str) -> UserToken | None:  # noqa: ARG002
        return self.token

    async def save(self, token: UserToken) -> None:
        self.token = token
        self.display_name = None

    async def renew(
        self, client_id: str, change: Callable[[UserToken | None], Awaitable[UserToken]]
    ) -> UserToken:
        self.token = await change(await self.load(client_id))
        return self.token

    async def delete(self, client_id: str) -> None:  # noqa: ARG002
        self.token = None

    async def account(self, client_id: str) -> SpotifyAccount | None:  # noqa: ARG002
        if self.token is None:
            return None
        return SpotifyAccount(self.token.scopes, self.display_name, self.token.obtained_at, None)

    async def set_display_name(self, client_id: str, name: str) -> None:  # noqa: ARG002
        self.display_name = name


@dataclass
class FakePendingLogins:
    logins: dict[str, PendingLogin] = field(default_factory=dict)

    async def add(self, login: PendingLogin, *, now: datetime) -> None:
        self.logins = {s: kept for s, kept in self.logins.items() if kept.expires_at > now}
        self.logins[login.state] = login

    async def take(self, state: str, user: str) -> PendingLogin | None:
        login = self.logins.get(state)
        if login is None or login.user != user:
            return None
        return self.logins.pop(state)
