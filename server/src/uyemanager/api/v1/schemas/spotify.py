"""The login to Spotify."""

from datetime import datetime
from typing import Self

from pydantic import BaseModel, ConfigDict, Field

from uyemanager.app.spotify_login import (
    LoginOverview,
)


class SpotifyLoginOut(BaseModel):
    missing_variables: list[str] = Field(
        description="Environment variables to set before the web client can log in"
    )
    redirect_uri: str | None = Field(
        description="Where Spotify returns to; it must be in the Spotify dashboard exactly"
    )
    logged_in: bool
    display_name: str | None
    scopes: list[str] = Field(description="What the login allows")
    missing_scopes: list[str] = Field(description="What the scans need beyond that")
    missing_player_scopes: list[str] = Field(
        description="What only the player needs beyond that; empty when not logged in"
    )
    authorized_at: datetime | None = Field(description="When the login was made, where known")
    renewal_failed_at: datetime | None = Field(
        description="When Spotify last refused to renew it; null once it works again"
    )

    @classmethod
    def of(cls, login: LoginOverview) -> Self:
        account = login.account
        return cls(
            missing_variables=list(login.missing_variables),
            redirect_uri=login.redirect_uri,
            logged_in=account is not None,
            display_name=account.display_name if account else None,
            scopes=list(account.scopes) if account else [],
            missing_scopes=list(login.missing_scopes),
            missing_player_scopes=list(login.missing_player_scopes),
            authorized_at=account.authorized_at if account else None,
            renewal_failed_at=account.renewal_failed_at if account else None,
        )


class SpotifyPlayerTokenOut(BaseModel):
    """An access token for the Web Playback SDK. The refresh token stays on the server."""

    access_token: str
    expires_at: datetime


class SpotifyAuthorizationOut(BaseModel):
    authorize_url: str


class SpotifyReturn(BaseModel):
    """The query of the address Spotify returned to."""

    model_config = ConfigDict(extra="forbid")

    state: str = Field(min_length=1, max_length=200)
    code: str | None = Field(default=None, max_length=2000)
    error: str | None = Field(default=None, max_length=200)
