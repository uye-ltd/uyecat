"""Offline replay of stored Bandcamp documents through the current parser."""

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.bandcamp.conftest import FROZEN_NOW, document
from uyecat.app.backfill import BandcampBackfillUseCase
from uyecat.domain.bandcamp import (
    BandcampAccount,
    BandcampEntityType,
    BandcampItemType,
    BandcampRawPayload,
    BandcampRelease,
)
from uyecat.infra.bandcamp.parser import HtmlBandcampParser
from uyecat.infra.db.bandcamp.models import (
    BandcampRawPayloadRow,
    BandcampReleaseRow,
    BandcampTaskEntityRow,
    BandcampTrackRow,
)
from uyecat.infra.db.bandcamp.repository import SqlAlchemyBandcampRepository
from uyecat.infra.db.bandcamp.uow import SqlAlchemyBandcampUnitOfWork
from uyecat.infra.db.models import TaskRow

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

ALBUM = BandcampItemType.album


@pytest.fixture
def factory(
    session_factory: async_sessionmaker[AsyncSession],
) -> async_sessionmaker[AsyncSession]:
    return session_factory


async def seed(factory: async_sessionmaker[AsyncSession]) -> None:
    async with SqlAlchemyBandcampUnitOfWork(factory) as uow:
        await uow.bandcamp.upsert_accounts(
            [BandcampAccount(id=100, name="Old name", host="label.example.com")]
        )
        await uow.bandcamp.upsert_release(
            BandcampRelease(item_type=ALBUM, id=5, account_id=100, title="Old title")
        )
        await uow.bandcamp.upsert_raw_payloads(
            [
                BandcampRawPayload(
                    BandcampEntityType.account,
                    100,
                    document("account", "https://label.example.com"),
                ),
                BandcampRawPayload(
                    BandcampEntityType.album,
                    5,
                    document("album", "https://label.example.com/album/five"),
                ),
            ]
        )
        await uow.commit()


async def test_backfill_replays_account_and_release_documents(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    await seed(factory)

    report = await BandcampBackfillUseCase(
        lambda task_id=None: SqlAlchemyBandcampUnitOfWork(factory, task_id=task_id),
        HtmlBandcampParser(),
    ).execute()

    assert report.payloads_read == 2
    assert report.payloads_skipped == 0
    assert report.counters == {"accounts": 1, "releases": 1}
    async with factory() as session:
        repo = SqlAlchemyBandcampRepository(session)
        account = await repo.get_account(100)
        release = await repo.get_release(ALBUM, 5)
        tracks = (await session.scalars(select(BandcampTrackRow))).all()
    assert account is not None
    assert (account.name, account.location, account.fetched_at) == (
        "Example Label",
        "Oslo",
        FROZEN_NOW,
    )
    assert release is not None
    assert (release.title, release.artist, release.fetched_at) == (
        "Five",
        "Band",
        FROZEN_NOW,
    )
    assert [track.title for track in tracks] == ["One", "Two"]
    assert [track.title for track in release.tracks] == ["One", "Two"]


async def test_backfill_dry_run_reads_but_changes_nothing(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    await seed(factory)

    report = await BandcampBackfillUseCase(
        lambda task_id=None: SqlAlchemyBandcampUnitOfWork(factory, task_id=task_id),
        HtmlBandcampParser(),
    ).execute(dry_run=True)

    assert report.dry_run is True
    assert report.counters == {"accounts": 1, "releases": 1}
    async with factory() as session:
        repo = SqlAlchemyBandcampRepository(session)
        account = await repo.get_account(100)
        release = await repo.get_release(ALBUM, 5)
    assert account is not None
    assert account.name == "Old name"
    assert release is not None
    assert release.title == "Old title"


async def test_backfill_skips_mismatched_and_unreadable_documents(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    async with SqlAlchemyBandcampUnitOfWork(factory) as uow:
        await uow.bandcamp.upsert_raw_payloads(
            [
                BandcampRawPayload(
                    BandcampEntityType.album,
                    999,
                    document("album", "https://label.example.com/album/five"),
                ),
                BandcampRawPayload(
                    BandcampEntityType.track,
                    5,
                    document("not_release", "https://label.example.com/track/5"),
                ),
            ]
        )
        await uow.commit()

    report = await BandcampBackfillUseCase(
        lambda task_id=None: SqlAlchemyBandcampUnitOfWork(factory, task_id=task_id),
        HtmlBandcampParser(),
    ).execute()

    assert report.payloads_read == 2
    assert report.payloads_skipped == 2
    assert report.counters == {}


async def test_backfill_writes_no_task_links_or_raw_payloads(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    await seed(factory)
    await BandcampBackfillUseCase(
        lambda task_id=None: SqlAlchemyBandcampUnitOfWork(factory, task_id=task_id),
        HtmlBandcampParser(),
    ).execute()

    async with factory() as session:
        assert await session.scalar(select(func.count()).select_from(TaskRow)) == 0
        assert await session.scalar(select(func.count()).select_from(BandcampTaskEntityRow)) == 0
        assert await session.scalar(select(func.count()).select_from(BandcampRawPayloadRow)) == 2


async def test_backfill_keeps_the_original_fetch_time(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    await seed(factory)
    await BandcampBackfillUseCase(
        lambda task_id=None: SqlAlchemyBandcampUnitOfWork(factory, task_id=task_id),
        HtmlBandcampParser(),
    ).execute()

    async with factory() as session:
        release = await session.get(BandcampReleaseRow, ("album", 5))
    assert release is not None
    assert release.fetched_at == FROZEN_NOW


async def test_backfill_preserves_the_feature_marker(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    await seed(factory)
    async with factory() as session:
        row = await session.get(BandcampReleaseRow, ("album", 5))
        assert row is not None
        row.is_feature = True
        await session.commit()

    await BandcampBackfillUseCase(
        lambda task_id=None: SqlAlchemyBandcampUnitOfWork(factory, task_id=task_id),
        HtmlBandcampParser(),
    ).execute()

    async with factory() as session:
        row = await session.get(BandcampReleaseRow, ("album", 5))
    assert row is not None
    assert row.is_feature is True
