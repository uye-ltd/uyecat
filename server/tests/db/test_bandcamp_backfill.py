"""Offline replay of stored Bandcamp documents through the current parser."""

from datetime import timedelta

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from uyecat.app.stop import (
    StopController,
    StopReason,
)
from uyecat.domain.bandcamp import (
    BandcampAccount,
    BandcampDocument,
    BandcampEntityType,
    BandcampItemType,
    BandcampRawPayload,
    BandcampRelease,
)
from uyecat.infra.bandcamp.parser import (
    HtmlBandcampParser,
)
from uyecat_tests.bandcamp.conftest import (
    FROZEN_NOW,
    document,
)
from uyemanager.app.backfill import (
    BandcampBackfillUseCase,
)
from uyemanager.infra.db.bandcamp.models import (
    BandcampAccountRow,
    BandcampRawPayloadRow,
    BandcampReleaseRow,
    BandcampTaskEntityRow,
    BandcampTrackRow,
)
from uyemanager.infra.db.bandcamp.repository import (
    SqlAlchemyBandcampRepository,
)
from uyemanager.infra.db.bandcamp.uow import (
    SqlAlchemyBandcampUnitOfWork,
)
from uyemanager.infra.db.models import (
    TaskRow,
)

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

ALBUM = BandcampItemType.album
# Rows seeded as collected before their documents were fetched, so a replay applies.
EARLIER = FROZEN_NOW - timedelta(days=1)
LATER = FROZEN_NOW + timedelta(days=1)


@pytest.fixture
def factory(
    session_factory: async_sessionmaker[AsyncSession],
) -> async_sessionmaker[AsyncSession]:
    return session_factory


async def seed(factory: async_sessionmaker[AsyncSession]) -> None:
    async with SqlAlchemyBandcampUnitOfWork(factory) as uow:
        await uow.bandcamp.upsert_accounts(
            [BandcampAccount(id=100, name="Old name", host="label.example.com", fetched_at=EARLIER)]
        )
        await uow.bandcamp.upsert_release(
            BandcampRelease(
                item_type=ALBUM, id=5, account_id=100, title="Old title", fetched_at=EARLIER
            )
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


async def test_backfill_holds_only_one_page_of_documents_at_a_time(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    await seed(factory)
    loaded: list[int] = []
    seen_at_parse: list[int] = []

    class Spy(HtmlBandcampParser):
        def parse_account(self, document: BandcampDocument) -> BandcampAccount | None:
            seen_at_parse.append(len(loaded))
            return super().parse_account(document)

    def on_load(row: BandcampRawPayloadRow, _context: object) -> None:
        loaded.append(row.id)

    event.listen(BandcampRawPayloadRow, "load", on_load)
    try:
        report = await BandcampBackfillUseCase(
            lambda task_id=None: SqlAlchemyBandcampUnitOfWork(factory, task_id=task_id),
            Spy(),
            batch_size=1,
        ).execute()
    finally:
        event.remove(BandcampRawPayloadRow, "load", on_load)

    assert seen_at_parse == [1]
    assert (report.payloads_read, len(loaded)) == (2, 2)


async def test_backfill_stops_between_pages(factory: async_sessionmaker[AsyncSession]) -> None:
    await seed(factory)
    stop = StopController()

    class Interrupted(HtmlBandcampParser):
        def parse_account(self, document: BandcampDocument) -> BandcampAccount | None:
            stop.request(StopReason.interrupted)
            return super().parse_account(document)

    report = await BandcampBackfillUseCase(
        lambda task_id=None: SqlAlchemyBandcampUnitOfWork(factory, task_id=task_id),
        Interrupted(),
        stop=stop,
        batch_size=1,
    ).execute()

    assert report.stop_reason is StopReason.interrupted
    assert (report.payloads_read, report.counters) == (1, {"accounts": 1})
    async with factory() as session:
        account = await session.get(BandcampAccountRow, 100)
        release = await session.get(BandcampReleaseRow, ("album", 5))
    assert account is not None
    assert account.name != "Old name"  # the page in hand was finished
    assert release is not None
    assert release.title == "Old title"


async def test_backfill_accepts_a_release_stored_before_its_account(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    async with SqlAlchemyBandcampUnitOfWork(factory) as uow:
        await uow.bandcamp.upsert_raw_payloads(
            [
                BandcampRawPayload(
                    BandcampEntityType.album,
                    5,
                    document("album", "https://label.example.com/album/five"),
                )
            ]
        )
        await uow.bandcamp.upsert_raw_payloads(
            [
                BandcampRawPayload(
                    BandcampEntityType.account,
                    100,
                    document("account", "https://label.example.com"),
                )
            ]
        )
        await uow.commit()

    await BandcampBackfillUseCase(
        lambda task_id=None: SqlAlchemyBandcampUnitOfWork(factory, task_id=task_id),
        HtmlBandcampParser(),
        batch_size=1,
    ).execute()

    async with factory() as session:
        account = await SqlAlchemyBandcampRepository(session).get_account(100)
    assert account is not None
    assert (account.name, account.is_stub) == ("Example Label", False)


async def test_backfill_does_not_bring_a_gone_release_back(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    await seed(factory)
    async with SqlAlchemyBandcampUnitOfWork(factory) as uow:
        await uow.bandcamp.mark_gone(ALBUM, 5)
        await uow.commit()
    async with factory() as session:
        before = await session.get(BandcampReleaseRow, ("album", 5))
    assert before is not None

    await BandcampBackfillUseCase(
        lambda task_id=None: SqlAlchemyBandcampUnitOfWork(factory, task_id=task_id),
        HtmlBandcampParser(),
    ).execute()

    async with factory() as session:
        row = await session.get(BandcampReleaseRow, ("album", 5))
    assert row is not None
    assert (row.title, row.gone_at) == ("Five", before.gone_at)


async def test_backfill_keeps_the_host_the_account_was_asked_by(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    await seed(factory)
    async with SqlAlchemyBandcampUnitOfWork(factory) as uow:
        # The stored document is the page the request was redirected to.
        await uow.bandcamp.upsert_accounts(
            [
                BandcampAccount(
                    id=100, name="Old name", host="asked.bandcamp.com", fetched_at=EARLIER
                )
            ]
        )
        await uow.commit()

    await BandcampBackfillUseCase(
        lambda task_id=None: SqlAlchemyBandcampUnitOfWork(factory, task_id=task_id),
        HtmlBandcampParser(),
    ).execute()

    async with factory() as session:
        account = await SqlAlchemyBandcampRepository(session).get_account(100)
    assert account is not None
    assert (account.name, account.host) == ("Example Label", "asked.bandcamp.com")


async def test_backfill_goes_on_past_a_document_the_parser_cannot_read(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    url = "https://label.example.com/album/broken"
    async with SqlAlchemyBandcampUnitOfWork(factory) as uow:
        await uow.bandcamp.upsert_raw_payloads(
            [
                BandcampRawPayload(
                    BandcampEntityType.album,
                    1,
                    BandcampDocument(url=url, body='<div data-tralbum="{oops"></div>'),
                )
            ]
        )
        await uow.commit()
    await seed(factory)

    report = await BandcampBackfillUseCase(
        lambda task_id=None: SqlAlchemyBandcampUnitOfWork(factory, task_id=task_id),
        HtmlBandcampParser(),
        batch_size=1,
    ).execute()

    assert (report.payloads_read, report.payloads_skipped) == (3, 1)
    assert report.counters == {"accounts": 1, "releases": 1}
    async with factory() as session:
        release = await SqlAlchemyBandcampRepository(session).get_release(ALBUM, 5)
    assert release is not None
    assert release.title == "Five"


@pytest.mark.parametrize("dry_run", [False, True])
async def test_backfill_leaves_rows_newer_than_their_documents(
    factory: async_sessionmaker[AsyncSession], dry_run: bool
) -> None:
    await seed(factory)
    # Collected again with the raw payloads switched off: the documents stayed old.
    async with SqlAlchemyBandcampUnitOfWork(factory) as uow:
        await uow.bandcamp.upsert_accounts(
            [BandcampAccount(id=100, name="New name", fetched_at=LATER)]
        )
        await uow.bandcamp.upsert_release(
            BandcampRelease(
                item_type=ALBUM, id=5, account_id=100, title="New title", fetched_at=LATER
            )
        )
        await uow.commit()

    report = await BandcampBackfillUseCase(
        lambda task_id=None: SqlAlchemyBandcampUnitOfWork(factory, task_id=task_id),
        HtmlBandcampParser(),
    ).execute(dry_run=dry_run)

    assert (report.payloads_read, report.payloads_skipped, report.counters) == (2, 2, {})
    async with factory() as session:
        repo = SqlAlchemyBandcampRepository(session)
        account = await repo.get_account(100)
        release = await repo.get_release(ALBUM, 5)
    assert account is not None
    assert (account.name, account.fetched_at) == ("New name", LATER)
    assert release is not None
    assert (release.title, release.tracks, release.fetched_at) == ("New title", (), LATER)


async def test_backfill_replays_a_document_over_a_row_of_the_same_time_or_a_stub(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    await seed(factory)
    async with SqlAlchemyBandcampUnitOfWork(factory) as uow:
        await uow.bandcamp.upsert_release(
            BandcampRelease(
                item_type=ALBUM, id=5, account_id=100, title="Same time", fetched_at=FROZEN_NOW
            )
        )
        await uow.commit()
    async with factory() as session:
        row = await session.get(BandcampAccountRow, 100)
        assert row is not None
        row.is_stub, row.fetched_at = True, None
        await session.commit()

    report = await BandcampBackfillUseCase(
        lambda task_id=None: SqlAlchemyBandcampUnitOfWork(factory, task_id=task_id),
        HtmlBandcampParser(),
    ).execute()

    assert (report.payloads_skipped, report.counters) == (0, {"accounts": 1, "releases": 1})
