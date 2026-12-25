"""Postgres-backed storage for the user's OAuth authorization."""

from collections.abc import Awaitable, Callable

from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from uyecat.infra.spotify.user_auth import (
    UserToken,
)
from uyemanager.infra.db.models import (
    OAuthTokenRow,
)


class SqlAlchemyTokenStore:
    """Reads and writes the single authorization row, each call in its own transaction.

    Owning its own sessions keeps login independent of whatever unit of work a command
    happens to be running.
    """

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def load(self, client_id: str) -> UserToken | None:
        async with self._session_factory() as session:
            row = await session.get(OAuthTokenRow, client_id)
            return _to_token(row) if row is not None else None

    async def save(self, token: UserToken) -> None:
        async with self._session_factory() as session:
            await _write(session, token)
            await session.commit()

    async def renew(
        self, client_id: str, change: Callable[[UserToken | None], Awaitable[UserToken]]
    ) -> UserToken:
        """Hold the row for as long as *change* takes, a request to Spotify included.

        The lock belongs to the transaction, so it needs no session of its own and works through
        a pooler. Reading the token does not wait for it.
        """
        async with self._session_factory() as session:
            row = await session.get(OAuthTokenRow, client_id, with_for_update=True)
            stored = _to_token(row) if row is not None else None
            token = await change(stored)
            if token != stored:
                await _write(session, token)
            await session.commit()
            return token

    async def delete(self, client_id: str) -> None:
        async with self._session_factory() as session:
            await session.execute(delete(OAuthTokenRow).where(OAuthTokenRow.client_id == client_id))
            await session.commit()


async def _write(session: AsyncSession, token: UserToken) -> None:
    values = {
        "client_id": token.client_id,
        "access_token": token.access_token,
        "refresh_token": token.refresh_token,
        "expires_at": token.expires_at,
        "scopes": list(token.scopes),
        "obtained_at": token.obtained_at,
    }
    statement = pg_insert(OAuthTokenRow).values(values)
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=["client_id"],
            set_={key: statement.excluded[key] for key in values if key != "client_id"},
        )
    )


def _to_token(row: OAuthTokenRow) -> UserToken:
    return UserToken(
        client_id=row.client_id,
        access_token=row.access_token,
        refresh_token=row.refresh_token,
        expires_at=row.expires_at,
        scopes=tuple(row.scopes),
        obtained_at=row.obtained_at,
    )
