"""Postgres-backed storage for the user's OAuth authorization."""

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from spotify_scraper.infrastructure.db.models import OAuthTokenRow
from spotify_scraper.infrastructure.spotify.user_auth import UserToken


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
        values = {
            "client_id": token.client_id,
            "access_token": token.access_token,
            "refresh_token": token.refresh_token,
            "expires_at": token.expires_at,
            "scopes": list(token.scopes),
            "obtained_at": token.obtained_at,
        }
        statement = pg_insert(OAuthTokenRow).values(values)
        async with self._session_factory() as session:
            await session.execute(
                statement.on_conflict_do_update(
                    index_elements=["client_id"],
                    set_={key: statement.excluded[key] for key in values if key != "client_id"},
                )
            )
            await session.commit()

    async def delete(self, client_id: str) -> None:
        async with self._session_factory() as session:
            await session.execute(delete(OAuthTokenRow).where(OAuthTokenRow.client_id == client_id))
            await session.commit()

    async def load_all(self) -> list[UserToken]:
        """Every stored authorization, used to carry logins across a schema reset."""
        async with self._session_factory() as session:
            rows = (await session.execute(select(OAuthTokenRow))).scalars().all()
            return [_to_token(row) for row in rows]


def _to_token(row: OAuthTokenRow) -> UserToken:
    return UserToken(
        client_id=row.client_id,
        access_token=row.access_token,
        refresh_token=row.refresh_token,
        expires_at=row.expires_at,
        scopes=tuple(row.scopes),
        obtained_at=row.obtained_at,
    )
