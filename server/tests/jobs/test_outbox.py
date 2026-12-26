"""Sending what waits in the outbox."""

from dataclasses import dataclass, field
from datetime import timedelta

import pytest

from tests.jobs.fakes import (
    Clock,
    FakeJobDatabase,
)
from uyemanager.jobs.notices import (
    EXPIRES_AFTER,
    OutgoingMessage,
)
from uyemanager.jobs.outbox import (
    MessageDeferredError,
    MessageRefusedError,
    NotificationSender,
    NotificationsOffError,
    NotificationsUseCase,
)


@dataclass
class FakeMessenger:
    # Raised in turn by the next deliveries.
    failures: list[Exception] = field(default_factory=list)
    delivered: list[OutgoingMessage] = field(default_factory=list)
    attempts: int = 0

    async def deliver(self, message: OutgoingMessage) -> None:
        self.attempts += 1
        if self.failures:
            raise self.failures.pop(0)
        self.delivered.append(message)


@pytest.fixture
def messenger() -> FakeMessenger:
    return FakeMessenger()


@pytest.fixture
def sender(database: FakeJobDatabase, messenger: FakeMessenger, clock: Clock) -> NotificationSender:
    return NotificationSender(database, messenger, clock=clock)


@pytest.fixture
def notifications(database: FakeJobDatabase, clock: Clock) -> NotificationsUseCase:
    return NotificationsUseCase(database, configured=True, clock=clock)


async def test_a_message_goes_once(
    sender: NotificationSender, notifications: NotificationsUseCase, messenger: FakeMessenger
) -> None:
    assert (await notifications.send_test()).state.pending == 1

    assert await sender.send_next()
    assert not await sender.send_next()

    assert [message.title for message in messenger.delivered] == ["Test message from uyecat"]
    overview = await notifications.show()
    assert (overview.state.pending, overview.state.error) == (0, None)
    assert overview.state.last_sent_at


async def test_what_could_not_go_waits_longer_each_time_and_then_goes(
    sender: NotificationSender,
    notifications: NotificationsUseCase,
    messenger: FakeMessenger,
    clock: Clock,
) -> None:
    messenger.failures = [MessageDeferredError("tg-alerter did not answer")] * 2
    await notifications.send_test()

    assert not await sender.send_next()
    assert (await notifications.show()).state.error == "tg-alerter did not answer"
    clock.pass_(seconds=29)
    assert not await sender.send_next()
    assert messenger.attempts == 1
    clock.pass_(seconds=1)
    assert not await sender.send_next()
    clock.pass_(seconds=59)
    assert not await sender.send_next()
    clock.pass_(seconds=1)
    assert await sender.send_next()

    assert (await notifications.show()).state.error is None


async def test_the_time_the_service_names_is_waited(
    sender: NotificationSender,
    notifications: NotificationsUseCase,
    messenger: FakeMessenger,
    clock: Clock,
) -> None:
    messenger.failures = [MessageDeferredError("tg-alerter answered 503", retry_after=600)]
    await notifications.send_test()
    await sender.send_next()

    clock.pass_(seconds=599)
    assert not await sender.send_next()
    clock.pass_(seconds=1)
    assert await sender.send_next()


async def test_a_refused_message_is_given_up(
    sender: NotificationSender,
    notifications: NotificationsUseCase,
    messenger: FakeMessenger,
    clock: Clock,
) -> None:
    messenger.failures = [MessageRefusedError("tg-alerter answered 400")]
    await notifications.send_test()

    assert await sender.send_next()
    clock.pass_(hours=1)
    assert not await sender.send_next()

    overview = await notifications.show()
    assert (overview.state.pending, overview.state.error) == (0, "tg-alerter answered 400")
    assert messenger.attempts == 1


async def test_old_news_expires(
    sender: NotificationSender,
    notifications: NotificationsUseCase,
    messenger: FakeMessenger,
    clock: Clock,
) -> None:
    await notifications.send_test()
    clock.pass_(seconds=(EXPIRES_AFTER + timedelta(seconds=1)).total_seconds())

    assert not await sender.send_next()

    assert messenger.attempts == 0
    assert (await notifications.show()).state.pending == 0


async def test_without_a_service_no_test_is_sent(database: FakeJobDatabase) -> None:
    notifications = NotificationsUseCase(database, configured=False)

    with pytest.raises(NotificationsOffError):
        await notifications.send_test()

    assert not (await notifications.show()).configured
    assert not database.state.notices
