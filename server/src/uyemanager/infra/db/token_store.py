"""Postgres-backed storage for the user's OAuth authorization."""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from sqlalchemy import delete, func, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from uyecat.infra.spotify.errors import (
    SpotifyRenewalError,
)
from uyecat.infra.spotify.user_auth import (
    UserToken,
)
from uyemanager.domain.spotify_account import (
    SpotifyAccount,
)
from uyemanager.infra.db.jobs.outbox import (
    SqlAlchemyNoticeRepository,
)
from uyemanager.infra.db.models import (
    OAuthTokenRow,
)
from uyemanager.jobs.notices import (
    login_lost,
)


class SqlAlchemyTokenStore:
    """Reads and writes the single authorization row, each call in its own transaction.

    Owning its own sessions keeps login independent of whatever unit of work a command
    happens to be running.
    """

    def __init__(
        self, session_factory: async_sessionmaker[AsyncSession], *, notify: bool = False
    ) -> None:
        """With *notify* a refused renewal is put into the outbox."""
        self._session_factory = session_factory
        self._notify = notify

    async def load(self, client_id: str) -> UserToken | None:
        async with self._session_factory() as session:
            row = await session.get(OAuthTokenRow, client_id)
            return _to_token(row) if row is not None else None

    async def save(self, token: UserToken) -> None:
        """Store a new login. Nothing that was said of the one before holds for it."""
        async with self._session_factory() as session:
            await _write(
                session,
                token,
                display_name=None,
                authorized_at=token.obtained_at,
                renewal_failed_at=None,
            )
            await session.commit()

    async def account(self, client_id: str) -> SpotifyAccount | None:
        async with self._session_factory() as session:
            row = await session.get(OAuthTokenRow, client_id)
            if row is None:
                return None
            return SpotifyAccount(
                tuple(row.scopes), row.display_name, row.authorized_at, row.renewal_failed_at
            )

    async def set_display_name(self, client_id: str, name: str) -> None:
        async with self._session_factory() as session:
            await session.execute(
                update(OAuthTokenRow)
                .where(OAuthTokenRow.client_id == client_id)
                .values(display_name=name)
            )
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
            try:
                token = await change(stored)
            except SpotifyRenewalError:
                if row is not None:
                    if row.renewal_failed_at is None:
                        notices = SqlAlchemyNoticeRepository(session, enabled=self._notify)
                        await notices.add(login_lost(row.obtained_at, datetime.now(UTC)))
                    row.renewal_failed_at = func.now()
                    await session.commit()
                raise
            if token != stored:
                await _write(session, token, renewal_failed_at=None)
            await session.commit()
            return token

    async def delete(self, client_id: str) -> None:
        async with self._session_factory() as session:
            await session.execute(delete(OAuthTokenRow).where(OAuthTokenRow.client_id == client_id))
            await session.commit()


async def _write(session: AsyncSession, token: UserToken, **about: object) -> None:
    """Write the token, and *about* the login what is given; the rest stays."""
    values = about | {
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
