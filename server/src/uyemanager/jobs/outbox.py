"""Sending what waits in the outbox, and what the user sees of it.

A message is claimed in one short transaction, sent with none open, and its end noted in another.
The claim puts the next attempt ahead, so that no second worker takes it meanwhile and one that
dies leaves it to be tried again. It may then arrive twice at the service, which knows its id and
posts it once.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final, Protocol

import structlog

from uyemanager.jobs.models import (
    JobError,
)
from uyemanager.jobs.notices import (
    OutboxState,
    OutgoingMessage,
    test_notice,
)
from uyemanager.jobs.ports import (
    JobUnitOfWorkFactory,
)

log = structlog.get_logger(__name__)

# How long a claim holds a message, far longer than one request takes.
CLAIM: Final = timedelta(minutes=1)
_FIRST_RETRY: Final = timedelta(seconds=30)
_LONGEST_RETRY: Final = timedelta(minutes=15)


class NotificationsOffError(JobError):
    """No service to send messages through is configured."""


class MessageRefusedError(Exception):
    """The service will never take this message."""


class MessageDeferredError(Exception):
    """The service did not take the message now, and may later."""

    def __init__(self, reason: str, retry_after: float | None = None) -> None:
        super().__init__(reason)
        self.retry_after = retry_after


class Messenger(Protocol):
    async def deliver(self, message: OutgoingMessage) -> None:
        """Hand a message to the service.

        Raises:
            MessageRefusedError: it will never be taken.
            MessageDeferredError: try again later.
        """
        ...


class NotificationSender:
    """The side a worker sees."""

    def __init__(
        self,
        uow_factory: JobUnitOfWorkFactory,
        messenger: Messenger,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._uow_factory = uow_factory
        self._messenger = messenger
        self._clock = clock

    async def send_next(self) -> bool:
        """Send one message that is due; true when it went, so that the next may follow."""
        now = self._clock()
        async with self._uow_factory() as uow:
            await uow.notices.expire(now)
            message = await uow.notices.claim(now, until=now + CLAIM)
            await uow.commit()
        if message is None:
            return False
        try:
            await self._messenger.deliver(message)
        except MessageRefusedError as exc:
            log.warning("notification refused, dropped", id=str(message.id), error=str(exc))
            async with self._uow_factory() as uow:
                await uow.notices.drop(message, self._clock(), str(exc))
                await uow.commit()
        except MessageDeferredError as exc:
            log.warning("notification not sent", id=str(message.id), error=str(exc))
            now = self._clock()
            wait = min(_FIRST_RETRY * 2 ** min(message.attempts - 1, 10), _LONGEST_RETRY)
            if exc.retry_after is not None:
                wait = max(wait, timedelta(seconds=exc.retry_after))
            async with self._uow_factory() as uow:
                await uow.notices.postpone(message, now, until=now + wait, error=str(exc))
                await uow.commit()
            return False
        else:
            async with self._uow_factory() as uow:
                await uow.notices.delivered(message, self._clock())
                await uow.commit()
        return True


@dataclass(frozen=True, slots=True)
class NotificationsOverview:
    configured: bool
    state: OutboxState


class NotificationsUseCase:
    """What the user does with notifications: see how they go, and send one to try."""

    def __init__(
        self,
        uow_factory: JobUnitOfWorkFactory,
        *,
        configured: bool,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._uow_factory = uow_factory
        self._configured = configured
        self._clock = clock

    async def show(self) -> NotificationsOverview:
        async with self._uow_factory() as uow:
            state = await uow.notices.state()
        return NotificationsOverview(self._configured, state)

    async def send_test(self) -> NotificationsOverview:
        """Put a test message into the outbox, for the worker to send."""
        if not self._configured:
            raise NotificationsOffError("notifications are not configured")
        async with self._uow_factory() as uow:
            await uow.notices.add(test_notice(self._clock()))
            await uow.commit()
        return await self.show()
