"""The outbox on a real database."""

import asyncio
from collections.abc import Callable
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.db.test_jobs import (
    app_role,  # noqa: F401 - a fixture
)
from tests.jobs.fakes import (
    DEFAULTS,
    DISCOGS,
    NOW,
    Clock,
    artist_job,
)
from tests.jobs.test_outbox import (
    FakeMessenger,
)
from uyecat.infra.spotify.errors import (
    SpotifyRenewalError,
)
from uyecat.infra.spotify.user_auth import (
    UserToken,
)
from uyemanager.infra.db.jobs.uow import (
    SqlAlchemyJobUnitOfWork,
)
from uyemanager.infra.db.token_store import (
    SqlAlchemyTokenStore,
)
from uyemanager.jobs.manage import (
    ManageJobsUseCase,
)
from uyemanager.jobs.notices import EXPIRES_AFTER
from uyemanager.jobs.notices import test_notice as a_test_notice
from uyemanager.jobs.outbox import (
    NotificationSender,
    NotificationsUseCase,
)
from uyemanager.jobs.transitions import (
    Outcome,
    Result,
)
from uyemanager.jobs.work_queue import (
    WorkQueue,
)

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

type Factory = async_sessionmaker[AsyncSession]
type Uows = Callable[[], SqlAlchemyJobUnitOfWork]


def outbox(factory: Factory, *, notify: bool = True) -> Uows:
    return lambda: SqlAlchemyJobUnitOfWork(factory, notify=notify)


async def count(factory: Factory, where: str = "true") -> int:
    async with factory() as session:
        found = await session.scalar(
            text(f"SELECT count(*) FROM ops.notifications WHERE {where}")  # noqa: S608
        )
        return int(found or 0)


async def test_an_event_is_put_in_once_and_only_when_asked_to(session_factory: Factory) -> None:
    notice = a_test_notice(NOW)
    async with outbox(session_factory, notify=False)() as uow:
        await uow.notices.add(notice)
        await uow.commit()
    assert await count(session_factory) == 0

    for _ in range(2):
        async with outbox(session_factory)() as uow:
            await uow.notices.add(notice)
            await uow.commit()

    assert await count(session_factory) == 1


async def test_two_senders_send_each_message_once(
    app_role: Factory,  # the role the application has on the server
    session_factory: Factory,
) -> None:
    uows = outbox(app_role)
    async with uows() as uow:
        for _ in range(12):
            await uow.notices.add(a_test_notice(NOW))
        await uow.commit()
    messenger = FakeMessenger()
    clock = Clock()

    async def drain() -> None:
        sender = NotificationSender(uows, messenger, clock=clock)
        while await sender.send_next():
            pass

    await asyncio.gather(drain(), drain(), drain())

    assert len(messenger.delivered) == len({m.id for m in messenger.delivered}) == 12
    assert await count(session_factory, "sent_at IS NOT NULL") == 12


async def test_a_message_outlives_the_one_who_wrote_and_the_one_who_took_it(
    session_factory: Factory,
) -> None:
    clock = Clock()
    async with outbox(session_factory)() as uow:
        await uow.notices.add(a_test_notice(clock.now))
        await uow.commit()

    # A worker takes it and dies before saying how it went.
    async with outbox(session_factory)() as uow:
        taken = await uow.notices.claim(clock.now, until=clock.now + timedelta(minutes=1))
        await uow.commit()
    assert taken
    messenger = FakeMessenger()
    sender = NotificationSender(outbox(session_factory), messenger, clock=clock)
    assert not await sender.send_next()

    clock.pass_(minutes=1)
    assert await sender.send_next()

    assert [(m.id, m.attempts) for m in messenger.delivered] == [(taken.id, 2)]


async def test_old_messages_expire_and_are_forgotten_later(session_factory: Factory) -> None:
    clock = Clock()
    uows = outbox(session_factory)
    async with uows() as uow:
        await uow.notices.add(a_test_notice(clock.now))
        await uow.commit()
    sender = NotificationSender(uows, FakeMessenger(), clock=clock)

    clock.pass_(seconds=EXPIRES_AFTER.total_seconds())
    assert not await sender.send_next()
    assert await count(session_factory, "dropped_at IS NOT NULL") == 1

    clock.pass_(days=31)
    assert not await sender.send_next()
    assert await count(session_factory) == 0


async def test_an_end_of_a_job_is_written_with_the_job(
    session_factory: Factory,
) -> None:
    clock = Clock()
    uows = outbox(session_factory)
    manage = ManageJobsUseCase(uows, defaults=DEFAULTS, clock=clock)
    queue = WorkQueue(uows, "w", defaults=DEFAULTS, clock=clock)
    job = await manage.create(artist_job())
    lease = await queue.claim(DISCOGS)
    assert lease

    await queue.settle(lease, Outcome(Result.failed, "boom"), done=0, total=1, requests=1)

    assert await count(session_factory, f"path = '/jobs/{job.id}' AND kind = 'job_failed'") == 1
    shown = await NotificationsUseCase(uows, configured=True).show()
    assert shown.state.pending == 1


@pytest.mark.parametrize(
    ("table", "kind"),
    [
        ("spotify.task_entities", "album"),
        ("discogs.task_entities", "release"),
        ("bandcamp.task_entities", "album"),
    ],
)
async def test_something_is_new_when_no_task_had_seen_it(
    session_factory: Factory, table: str, kind: str
) -> None:
    clock = Clock()
    uows = outbox(session_factory)
    manage = ManageJobsUseCase(uows, defaults=DEFAULTS, clock=clock)
    queue = WorkQueue(uows, "w", defaults=DEFAULTS, clock=clock)
    job = await manage.create(artist_job())
    lease = await queue.claim(DISCOGS)
    assert lease
    child, earlier = uuid4(), uuid4()

    async def saw(task: object, entity: int, at: object) -> None:
        async with session_factory() as session:
            await session.execute(
                text(
                    f"INSERT INTO {table} (task_id, entity_type, entity_id, role, first_seen_at,"  # noqa: S608
                    " last_seen_at) VALUES (:task, :kind, :entity, 'discovered', :at, :at)"
                ),
                {"task": task, "kind": kind, "entity": entity, "at": at},
            )
            await session.commit()

    async with session_factory() as session:
        for task, parent in ((child, lease.task.id), (earlier, None)):
            await session.execute(
                text(
                    "INSERT INTO ops.tasks (id, parent_id, source, kind, status, started_at,"
                    " params, counters) VALUES (:id, :parent, 'discogs', 'artist_catalog',"
                    " 'succeeded', :at, '{}', '{}')"
                ),
                {"id": task, "parent": parent, "at": NOW},
            )
        await session.commit()

    async def found() -> bool:
        async with uows() as uow:
            return await uow.jobs.found_new(job.id, job.created_at)

    await saw(earlier, 1, NOW - timedelta(days=1))
    await saw(lease.task.id, 1, NOW)
    assert not await found()

    # Also through the task of one artist among many.
    await saw(child, 2, NOW)
    assert await found()


async def test_a_refused_renewal_is_told_once(session_factory: Factory) -> None:
    store = SqlAlchemyTokenStore(session_factory, notify=True)
    token = UserToken("client", "access", "refresh", NOW, ("user-library-read",), NOW)
    await store.save(token)

    async def refuse(_: UserToken | None) -> UserToken:
        raise SpotifyRenewalError("token request rejected")

    for _ in range(2):
        with pytest.raises(SpotifyRenewalError):
            await store.renew("client", refuse)

    assert await count(session_factory, "kind = 'login_lost'") == 1
