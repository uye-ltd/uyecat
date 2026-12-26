"""The outbox of the messages to the user, ``ops.notifications``.

Writing takes no more than the rights on rows, and every read for sending locks one row only, so it
works through a pooler that shares connections between transactions.
"""

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any, Final
from uuid import uuid4

from sqlalchemy import ColumnElement, and_, delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from uyemanager.infra.db.jobs.models import (
    NotificationRow,
    SettingRow,
)
from uyemanager.infra.db.repository_base import (
    SqlWriteBase,
)
from uyemanager.jobs.notices import (
    EXPIRES_AFTER,
    Notice,
    OutboxState,
    OutgoingMessage,
    wanted,
)
from uyemanager.jobs.settings import (
    read_settings,
)

# Messages that are over are kept this long, and with them the keys of their events.
_KEPT: Final = timedelta(days=30)
_PENDING: Final[Sequence[ColumnElement[bool]]] = (
    NotificationRow.sent_at.is_(None),
    NotificationRow.dropped_at.is_(None),
)


class SqlAlchemyNoticeRepository(SqlWriteBase):
    def __init__(self, session: AsyncSession, *, enabled: bool) -> None:
        """Without *enabled* nothing is put in: nothing would ever send it."""
        super().__init__(session)
        self._enabled = enabled

    async def add(self, notice: Notice) -> None:
        if not self._enabled:
            return
        rows = await self._session.scalars(select(SettingRow))
        if not wanted(notice.kind, read_settings({row.key: row.value for row in rows})):
            return
        stmt = pg_insert(NotificationRow).values(
            id=uuid4(),
            event_key=notice.key,
            kind=notice.kind,
            title=notice.title,
            body=notice.body,
            path=notice.path,
            silent=notice.silent,
            created_at=notice.at,
            next_attempt_at=notice.at,
            expires_at=notice.at + EXPIRES_AFTER,
        )
        await self._session.execute(stmt.on_conflict_do_nothing(index_elements=["event_key"]))

    async def expire(self, now: datetime) -> None:
        await self._session.execute(
            update(NotificationRow)
            .where(*_PENDING, NotificationRow.expires_at <= now)
            .values(dropped_at=now)
            .execution_options(synchronize_session=False)
        )
        await self._session.execute(
            delete(NotificationRow)
            .where(NotificationRow.created_at < now - _KEPT)
            .execution_options(synchronize_session=False)
        )

    async def claim(self, now: datetime, *, until: datetime) -> OutgoingMessage | None:
        stmt = (
            select(NotificationRow)
            .where(*_PENDING, NotificationRow.next_attempt_at <= now)
            .order_by(NotificationRow.next_attempt_at, NotificationRow.created_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        row = await self._session.scalar(stmt)
        if row is None:
            return None
        row.attempts += 1
        row.next_attempt_at = until
        return OutgoingMessage(row.id, row.title, row.body, row.path, row.silent, row.attempts)

    async def delivered(self, message: OutgoingMessage, now: datetime) -> None:
        # Whoever holds it by now, it has arrived.
        await self._session.execute(
            update(NotificationRow)
            .where(NotificationRow.id == message.id)
            .values(sent_at=now)
            .execution_options(synchronize_session=False)
        )

    async def drop(self, message: OutgoingMessage, now: datetime, error: str) -> None:
        await self._note(message, dropped_at=now, error=error, error_at=now)

    async def postpone(
        self, message: OutgoingMessage, now: datetime, *, until: datetime, error: str
    ) -> None:
        await self._note(message, next_attempt_at=until, error=error, error_at=now)

    async def state(self) -> OutboxState:
        pending = await self._session.scalar(
            select(func.count()).select_from(NotificationRow).where(*_PENDING)
        )
        last_sent = await self._session.scalar(select(func.max(NotificationRow.sent_at)))
        failed = (
            await self._session.execute(
                select(NotificationRow.error, NotificationRow.error_at)
                .where(NotificationRow.error_at.is_not(None))
                .order_by(NotificationRow.error_at.desc())
                .limit(1)
            )
        ).one_or_none()
        # An error that a later message got past is over.
        if failed and last_sent and failed.error_at <= last_sent:
            failed = None
        return OutboxState(
            pending or 0,
            last_sent,
            failed.error if failed else None,
            failed.error_at if failed else None,
        )

    async def _note(self, message: OutgoingMessage, **values: Any) -> None:  # noqa: ANN401
        """Write how an attempt ended, unless another one has begun since."""
        mine = and_(NotificationRow.id == message.id, NotificationRow.attempts == message.attempts)
        await self._session.execute(
            update(NotificationRow)
            .where(mine)
            .values(values)
            .execution_options(synchronize_session=False)
        )
