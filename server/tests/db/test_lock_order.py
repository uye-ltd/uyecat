"""Two runs that store the same rows in a different order wait for each other, never deadlock."""

import asyncio
from collections.abc import Awaitable, Callable, Coroutine
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from uyecat.domain.bandcamp import (
    BandcampItemType,
)
from uyecat.domain.bandcamp import (
    ListedRelease as BandcampListedRelease,
)
from uyecat.domain.discogs import (
    DiscogsTarget,
    ListedMaster,
    ListedRelease,
)
from uyecat.domain.models import (
    AlbumProfile,
    EntityType,
    SourceId,
)
from uyecat.domain.ports import (
    UnitOfWork,
    UnitOfWorkFactory,
)
from uyecat_tests.factories import (
    make_album,
    make_artist,
    make_artist_credit,
    make_track,
    sid,
)
from uyemanager.infra.db.bandcamp.uow import (
    SqlAlchemyBandcampUnitOfWork,
)
from uyemanager.infra.db.discogs.uow import (
    SqlAlchemyDiscogsUnitOfWork,
)
from uyemanager.infra.db.identity import (
    IdentityResolver,
)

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


async def write_tracks(uow: UnitOfWork, ids: list[SourceId]) -> None:
    album = sid("album")
    await uow.catalog.upsert_tracks([make_track(source_id=v, album_source_id=album) for v in ids])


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
        (
            write_tracks,
            "SELECT 1 FROM spotify.album_tracks WHERE track_id ="
            " (SELECT track_id FROM spotify.track_external_ids WHERE external_id = 'b')",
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

    await run_against_each_other(
        session_factory, lock_second, run([second, first]), run([first, second])
    )


type SourceWrite = Callable[
    [async_sessionmaker[AsyncSession], int, list[int]], Coroutine[Any, Any, None]
]


async def list_discogs_releases(
    factory: async_sessionmaker[AsyncSession], target: int, ids: list[int]
) -> None:
    # Only the second release names a year, so it is written by a statement of its own.
    listed = [ListedRelease(id=i, title="T", year=1999 if i == SECOND else None) for i in ids]
    async with SqlAlchemyDiscogsUnitOfWork(factory) as uow:
        await uow.discogs.record_listing_page(
            DiscogsTarget.artist, target, listed, page=1, total_pages=1
        )
        await uow.commit()


async def list_discogs_masters(
    factory: async_sessionmaker[AsyncSession], target: int, ids: list[int]
) -> None:
    masters = [ListedMaster(id=i, title="T") for i in ids]
    async with SqlAlchemyDiscogsUnitOfWork(factory) as uow:
        await uow.discogs.record_listing_page(
            DiscogsTarget.artist, target, [], page=1, total_pages=1, masters=masters
        )
        await uow.commit()


async def list_bandcamp_releases(
    factory: async_sessionmaker[AsyncSession], target: int, ids: list[int]
) -> None:
    listed = [
        BandcampListedRelease(BandcampItemType.album, i, title="T", account_id=9) for i in ids
    ]
    async with SqlAlchemyBandcampUnitOfWork(factory) as uow:
        await uow.bandcamp.record_listing_page(
            target, listed, page=1, total_pages=1, has_more=False
        )
        await uow.commit()


FIRST, SECOND, THIRD = 101, 102, 103


@pytest.mark.parametrize(
    ("write", "table"),
    [
        (list_discogs_releases, "discogs.releases"),
        (list_discogs_masters, "discogs.masters"),
        (list_bandcamp_releases, "bandcamp.releases"),
    ],
)
async def test_walks_of_two_targets_do_not_deadlock_on_shared_stubs(
    session_factory: async_sessionmaker[AsyncSession], write: SourceWrite, table: str
) -> None:
    for target in (1, 2):
        await write(session_factory, target, [FIRST, SECOND])

    await run_against_each_other(
        session_factory,
        f"SELECT 1 FROM {table} WHERE id = {SECOND}",  # noqa: S608 - names from this file
        write(session_factory, 1, [SECOND, FIRST]),
        write(session_factory, 2, [FIRST, SECOND]),
    )


async def test_stubs_that_know_different_columns_are_still_written_in_one_order(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    for target in (1, 2):
        await list_discogs_releases(session_factory, target, [FIRST, SECOND, THIRD])

    await run_against_each_other(
        session_factory,
        f"SELECT 1 FROM discogs.releases WHERE id = {SECOND}",  # noqa: S608
        list_discogs_releases(session_factory, 1, [SECOND, THIRD]),
        list_discogs_releases(session_factory, 2, [FIRST, SECOND, THIRD]),
    )


async def test_restarting_a_target_does_not_deadlock_with_a_walk_of_another(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    # Stored last id first and analyzed, so that a plain UPDATE scans the table in that order.
    last = FIRST + 300
    await list_discogs_masters(session_factory, 1, [last])
    await list_discogs_masters(session_factory, 1, list(range(FIRST, last)))
    async with session_factory() as session:
        await session.execute(text("ANALYZE discogs.masters, discogs.master_listings"))
        await session.commit()

    async def restart() -> None:
        async with SqlAlchemyDiscogsUnitOfWork(session_factory) as uow:
            await uow.discogs.reset_sync_state(DiscogsTarget.artist, 1)
            await uow.commit()

    await run_against_each_other(
        session_factory,
        f"SELECT 1 FROM discogs.masters WHERE id = {FIRST}",  # noqa: S608
        list_discogs_masters(session_factory, 2, [FIRST, last]),
        restart(),
    )


async def run_against_each_other(
    session_factory: async_sessionmaker[AsyncSession],
    lock_second: str,
    one: Coroutine[Any, Any, None],
    other: Coroutine[Any, Any, None],
) -> None:
    """Run both while the row they share second is held, then let it go."""
    async with session_factory() as blocker, session_factory() as watcher:
        # Held until both runs wait, so that each has what it takes before that row.
        await blocker.execute(text(f"{lock_second} FOR UPDATE"))
        first = asyncio.create_task(one)
        await lock_waits(watcher, 1)
        second = asyncio.create_task(other)
        await lock_waits(watcher, 2)
        await blocker.rollback()
        await asyncio.gather(first, second)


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
