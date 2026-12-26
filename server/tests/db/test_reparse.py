"""The whole way of a reparse over a real database, under the rights of the server."""

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.conftest import (
    make_settings,
)
from uyecat.app.stop import (
    StopController,
)
from uyemanager.core.container import (
    jobs_context,
    reparse_context,
)
from uyemanager.core.settings import (
    DbSettings,
)
from uyemanager.jobs.reparse_queue import (
    ReparseRequestsUseCase,
)

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]


async def test_stored_responses_of_every_source_are_parsed_again(
    session_factory: async_sessionmaker[AsyncSession], app_dsn: str
) -> None:
    async with session_factory() as session, session.begin():
        await session.execute(
            text(
                "INSERT INTO discogs.raw_payloads"
                " (entity_type, entity_id, endpoint, payload, fetched_at)"
                " VALUES ('artist', 1, '/artists/1', '{}', now())"
            )
        )
    database = DbSettings(_env_file=None, url=app_dsn)  # type: ignore[call-arg]
    settings = make_settings().model_copy(update={"db": database})
    seen: list[tuple[int, int]] = []

    async with jobs_context(settings) as context, reparse_context(settings) as reparse:
        requests = ReparseRequestsUseCase(context.uow_factory)
        queue = context.reparse_queue("worker")
        await requests.request()
        lease = await queue.claim()
        assert lease
        assert await reparse.execute(
            StopController(), lambda done, total: seen.append((done, total))
        )
        await queue.finish(lease, *seen[-1])
        record = await requests.show()

    assert seen == [(0, 1), (1, 1)]
    assert (record.done, record.total, record.under_way) == (1, 1, False)
