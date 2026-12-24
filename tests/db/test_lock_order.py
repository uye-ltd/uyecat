"""Two runs that store the same rows in a different order wait for each other, never deadlock."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.db.factories import make_album, make_artist, make_artist_credit, make_track, sid
from uyecat.domain.models import AlbumProfile, EntityType, SourceId
from uyecat.domain.ports import UnitOfWork, UnitOfWorkFactory
from uyecat.infra.db.identity import IdentityResolver

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

type Write = Callable[[UnitOfWork, list[SourceId]], Awaitable[None]]

PROFILE = AlbumProfile("US", True, False)
NOW = datetime(2026, 1, 1, tzinfo=UTC)


async def write_artists(uow: UnitOfWork, ids: list[SourceId]) -> None:
    await uow.catalog.upsert_artists([make_artist(source_id=value) for value in ids])


async def write_credits(uow: UnitOfWork, ids: list[SourceId]) -> None:
    await uow.catalog.upsert_artist_credits([make_artist_credit(source_id=value) for value in ids])


async def write_completions(uow: UnitOfWork, ids: list[SourceId]) -> None:
    await uow.catalog.mark_albums_completed(ids, PROFILE, NOW)


async def lock_waits(session: AsyncSession, expected: int) -> None:
    """Return once that many transactions are waiting for a lock."""
    stmt = text(
        "SELECT count(*) FROM pg_stat_activity"
        " WHERE wait_event_type = 'Lock' AND datname = current_database()"
    )
    async with asyncio.timeout(10):
        while (await session.execute(stmt)).scalar_one() < expected:
            await session.rollback()  # activity is a snapshot, one per transaction
            await asyncio.sleep(0.01)


@pytest.mark.parametrize(
    ("write", "lock_second"),
    [
        (write_artists, "SELECT 1 FROM spotify.artist_external_ids WHERE external_id = 'b'"),
        (
            write_credits,
            "SELECT 1 FROM spotify.artists WHERE id ="
            " (SELECT artist_id FROM spotify.artist_external_ids WHERE external_id = 'b')",
        ),
        (
            write_completions,
            "SELECT 1 FROM spotify.album_completions WHERE album_id ="
            " (SELECT album_id FROM spotify.album_external_ids WHERE external_id = 'b')",
        ),
    ],
)
async def test_opposite_orders_do_not_deadlock(
    uow_factory: UnitOfWorkFactory,
    session_factory: async_sessionmaker[AsyncSession],
    write: Write,
    lock_second: str,
) -> None:
    first, second = sid("a"), sid("b")
    async with uow_factory() as uow:
        await uow.catalog.upsert_albums([make_album(source_id=v) for v in (first, second)])
        await write(uow, [first, second])
        await uow.commit()

    async def run(ids: list[SourceId]) -> None:
        async with uow_factory() as uow:
            await write(uow, ids)
            await uow.commit()

    async with session_factory() as blocker, session_factory() as watcher:
        # Held until both runs wait, so that each has what it takes before "b".
        await blocker.execute(text(f"{lock_second} FOR UPDATE"))
        one = asyncio.create_task(run([second, first]))
        await lock_waits(watcher, 1)
        other = asyncio.create_task(run([first, second]))
        await lock_waits(watcher, 2)
        await blocker.rollback()
        await asyncio.gather(one, other)


async def test_unseen_ids_are_claimed_in_one_order(session: AsyncSession) -> None:
    keys = await IdentityResolver(session).resolve(EntityType.artist, [sid("b"), sid("a")])

    assert keys[sid("a").key] < keys[sid("b").key]


async def test_rows_of_several_shapes_are_written_once_each_with_the_newest_value(
    uow_factory: UnitOfWorkFactory, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """Later rows win column by column, whatever order the statements go out in."""
    async with uow_factory() as uow:
        await uow.catalog.upsert_tracks(
            [
                make_track(
                    name="old", duration_ms=1, present_fields=frozenset({"name", "duration_ms"})
                ),
                make_track(
                    source_id=sid("other"), name="other", present_fields=frozenset({"name"})
                ),
                make_track(name="new", present_fields=frozenset({"name"})),
            ]
        )
        await uow.commit()
    async with session_factory() as session:
        rows = await session.execute(
            text("SELECT name, duration_ms FROM spotify.tracks ORDER BY 1")
        )
        assert [tuple(row) for row in rows] == [("new", 1), ("other", 0)]
