"""Logins of the web client that are under way: any server process may finish one."""

from datetime import datetime

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from uyemanager.domain.spotify_account import (
    PendingLogin,
)
from uyemanager.infra.db.models import (
    SpotifyLoginRow,
)


class SqlAlchemyPendingLogins:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def add(self, login: PendingLogin, *, now: datetime) -> None:
        async with self._session_factory() as session, session.begin():
            await session.execute(delete(SpotifyLoginRow).where(SpotifyLoginRow.expires_at <= now))
            session.add(
                SpotifyLoginRow(
                    state=login.state,
                    verifier=login.verifier,
                    user=login.user,
                    redirect_uri=login.redirect_uri,
                    expires_at=login.expires_at,
                )
            )

    async def take(self, state: str, user: str) -> PendingLogin | None:
        statement = (
            delete(SpotifyLoginRow)
            .where(SpotifyLoginRow.state == state, SpotifyLoginRow.user == user)
            .returning(SpotifyLoginRow)
        )
        async with self._session_factory() as session, session.begin():
            row = await session.scalar(statement)
            if row is None:
                return None
            return PendingLogin(row.state, row.verifier, row.user, row.redirect_uri, row.expires_at)
