"""Bandcamp repository against a real database."""

from dataclasses import replace
from datetime import UTC, date, datetime

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from uyecat.domain.bandcamp import (
    BandcampAccount,
    BandcampDocument,
    BandcampEntityType,
    BandcampItemType,
    BandcampRawPayload,
    BandcampRelease,
    BandcampTrack,
    ListedRelease,
)
from uyemanager.infra.db.bandcamp.models import (
    BandcampAccountRow,
    BandcampRawPayloadRow,
    BandcampReleaseRow,
    BandcampTrackRow,
)
from uyemanager.infra.db.bandcamp.repository import (
    SqlAlchemyBandcampRepository,
)
from uyemanager.infra.db.bandcamp.uow import (
    SqlAlchemyBandcampUnitOfWork,
)

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

T0 = datetime(2026, 1, 1, tzinfo=UTC)
T1 = datetime(2026, 2, 1, tzinfo=UTC)
ALBUM = BandcampItemType.album
TRACK = BandcampItemType.track


@pytest.fixture
def repo(session: AsyncSession) -> SqlAlchemyBandcampRepository:
    return SqlAlchemyBandcampRepository(session, clock=lambda: T0)


def release(
    item_type: BandcampItemType = ALBUM, release_id: int = 10, **kwargs: object
) -> BandcampRelease:
    base: dict[str, object] = {
        "account_id": 1,
        "title": "Album",
        "artist": "Band",
        "release_date": date(2020, 5, 1),
        "upc": "0 123456789012",
        "label": "Lab",
        "art_id": 77,
        "url": "https://a.example.com/album/x",
        "tags": ("one", "two"),
        "tracks": (
            BandcampTrack(
                title="T1", id=11, number=1, artist="Band", isrc="GB1", duration_seconds=61
            ),
            BandcampTrack(title="T2", id=12, number=2),
        ),
    }
    base.update(kwargs)
    return BandcampRelease(item_type=item_type, id=release_id, **base)  # type: ignore[arg-type]


async def test_a_release_round_trips_with_its_children(
    repo: SqlAlchemyBandcampRepository, session: AsyncSession
) -> None:
    await repo.upsert_release(release())
    await session.commit()

    stored = await repo.get_release(ALBUM, 10)

    assert stored is not None
    assert stored.account_id == 1
    assert stored.artist == "Band"
    assert stored.release_date == date(2020, 5, 1)
    assert stored.tags == ("one", "two")
    assert [(t.number, t.title, t.id) for t in stored.tracks] == [(1, "T1", 11), (2, "T2", 12)]
    assert stored.tracks[0].duration_seconds == 61
    assert stored.tracks[1].isrc == ""
    assert not stored.is_stub
    assert stored.fetched_at == T0


async def test_upc_is_normalized_for_comparison_and_kept_as_given(
    repo: SqlAlchemyBandcampRepository, session: AsyncSession
) -> None:
    await repo.upsert_release(release(ALBUM, 1, upc="0123456789012"))
    await repo.upsert_release(release(ALBUM, 2, upc="not a barcode"))
    await repo.upsert_release(release(ALBUM, 3, upc=""))
    await session.commit()

    rows = (
        await session.execute(select(BandcampReleaseRow).order_by(BandcampReleaseRow.id))
    ).scalars()
    assert [(r.upc, r.upc_normalized) for r in rows] == [
        ("0123456789012", "123456789012"),
        ("not a barcode", None),
        ("", None),
    ]


async def test_album_and_track_with_one_number_do_not_collide(
    repo: SqlAlchemyBandcampRepository, session: AsyncSession
) -> None:
    await repo.upsert_release(release(ALBUM, 5, title="The album"))
    await repo.upsert_release(release(TRACK, 5, title="The track", tracks=(), tags=()))
    await session.commit()

    album = await repo.get_release(ALBUM, 5)
    track = await repo.get_release(TRACK, 5)

    assert album is not None
    assert track is not None
    assert (album.title, len(album.tracks)) == ("The album", 2)
    assert (track.title, len(track.tracks)) == ("The track", 0)


async def test_rewriting_a_release_replaces_its_children(
    repo: SqlAlchemyBandcampRepository, session: AsyncSession
) -> None:
    await repo.upsert_release(release())
    await repo.upsert_release(release(tags=("three",), tracks=(BandcampTrack(title="Only"),)))
    await session.commit()

    stored = await repo.get_release(ALBUM, 10)

    assert stored is not None
    assert stored.tags == ("three",)
    assert [t.title for t in stored.tracks] == ["Only"]
    assert await session.scalar(select(func.count()).select_from(BandcampTrackRow)) == 1


async def test_a_release_with_nothing_but_its_key_is_storable(
    repo: SqlAlchemyBandcampRepository, session: AsyncSession
) -> None:
    await repo.upsert_release(BandcampRelease(item_type=TRACK, id=9, account_id=1))
    await session.commit()

    stored = await repo.get_release(TRACK, 9)

    assert stored is not None
    assert (stored.title, stored.release_date, stored.art_id, stored.tracks) == ("", None, None, ())


async def test_a_stub_never_overwrites_a_fetched_release_or_account(
    repo: SqlAlchemyBandcampRepository, session: AsyncSession
) -> None:
    await repo.upsert_accounts(
        [BandcampAccount(id=1, name="Real", host="a.example.com", is_label=True)]
    )
    await repo.upsert_release(release(title="Real title"))

    await repo.upsert_accounts([BandcampAccount(id=1, name="Stub", is_stub=True)])
    await repo.upsert_release(
        BandcampRelease(item_type=ALBUM, id=10, account_id=2, title="Stub", is_stub=True)
    )
    await repo.record_listing_page(
        1,
        [ListedRelease(item_type=ALBUM, id=10, title="Listed")],
        page=1,
        total_pages=1,
        has_more=False,
    )
    await session.commit()

    account = await repo.get_account(1)
    stored = await repo.get_release(ALBUM, 10)
    assert account is not None
    assert (account.name, account.is_label, account.is_stub) == ("Real", True, False)
    assert stored is not None
    assert (stored.title, stored.account_id, stored.is_stub) == ("Real title", 1, False)


async def test_a_full_write_replaces_a_stub_and_a_stub_may_refine_a_stub(
    repo: SqlAlchemyBandcampRepository, session: AsyncSession
) -> None:
    await repo.record_listing_page(
        1,
        [ListedRelease(item_type=ALBUM, id=10, url="https://x/a")],
        page=1,
        total_pages=None,
        has_more=True,
    )
    await repo.record_listing_page(
        1,
        [ListedRelease(item_type=ALBUM, id=10, title="Now titled")],
        page=2,
        total_pages=None,
        has_more=False,
    )
    await session.commit()
    stub = await repo.get_release(ALBUM, 10)
    assert stub is not None
    assert (stub.is_stub, stub.title, stub.url, stub.fetched_at) == (
        True,
        "Now titled",
        "https://x/a",
        None,
    )

    await repo.upsert_release(release())
    await session.commit()
    session.expire_all()

    stored = await repo.get_release(ALBUM, 10)
    assert stored is not None
    assert (stored.is_stub, stored.title, stored.fetched_at) == (False, "Album", T0)


async def test_the_database_refuses_a_fetched_row_without_a_time(session: AsyncSession) -> None:
    session.add(BandcampAccountRow(id=1, is_stub=False))

    with pytest.raises(IntegrityError):
        await session.commit()


async def test_item_type_is_constrained(session: AsyncSession) -> None:
    await session.execute(text("INSERT INTO bandcamp.accounts (id) VALUES (1)"))
    with pytest.raises(IntegrityError):
        await session.execute(
            text("INSERT INTO bandcamp.releases (item_type, id, account_id) VALUES ('video', 1, 1)")
        )


async def test_listing_pages_accumulate_and_advance_the_state(
    repo: SqlAlchemyBandcampRepository, session: AsyncSession
) -> None:
    await repo.record_listing_page(
        1,
        [ListedRelease(item_type=ALBUM, id=1), ListedRelease(item_type=TRACK, id=1)],
        page=1,
        total_pages=2,
        has_more=True,
    )
    state = await repo.get_sync_state(1)
    assert state is not None
    assert (state.next_page, state.total_pages, state.completed_at) == (2, 2, None)

    await repo.record_listing_page(
        1,
        [ListedRelease(item_type=ALBUM, id=1), ListedRelease(item_type=ALBUM, id=2)],
        page=2,
        total_pages=2,
        has_more=False,
    )
    await session.commit()

    state = await repo.get_sync_state(1)
    assert state is not None
    assert (state.next_page, state.completed_at) == (3, T0)
    assert [(r.item_type, r.id) for r in await repo.unfetched_releases(1)] == [
        (ALBUM, 1),
        (ALBUM, 2),
        (TRACK, 1),
    ]
    assert [r.id for r in await repo.unfetched_releases(1, limit=1)] == [1]
    assert await repo.unfetched_releases(2) == []
    # The keyset cursor follows the same (item_type, id) order as the result.
    assert [r.key for r in await repo.unfetched_releases(1, after=(ALBUM, 1))] == [
        (ALBUM, 2),
        (TRACK, 1),
    ]
    assert [r.key for r in await repo.unfetched_releases(1, after=(ALBUM, 2))] == [(TRACK, 1)]
    assert await repo.unfetched_releases(1, after=(TRACK, 1)) == []


async def test_gone_releases_are_not_due_until_the_state_is_reset(
    repo: SqlAlchemyBandcampRepository, session: AsyncSession
) -> None:
    await repo.record_listing_page(
        1,
        [ListedRelease(item_type=ALBUM, id=1), ListedRelease(item_type=ALBUM, id=2)],
        page=1,
        total_pages=1,
        has_more=False,
    )
    await repo.upsert_release(release(ALBUM, 1, account_id=1))
    await repo.mark_gone(ALBUM, 2)
    await session.commit()
    assert await repo.unfetched_releases(1) == []

    await SqlAlchemyBandcampRepository(session, clock=lambda: T1).reset_sync_state(1)
    await session.commit()

    state = await repo.get_sync_state(1)
    assert state is not None
    assert (state.next_page, state.completed_at) == (1, None)
    # Release 1 was fetched before the reset, release 2 is no longer gone.
    assert [r.id for r in await repo.unfetched_releases(1)] == [1, 2]


async def test_refresh_reopens_the_listing_without_making_fetched_releases_due(
    repo: SqlAlchemyBandcampRepository, session: AsyncSession
) -> None:
    await repo.record_listing_page(
        1,
        [ListedRelease(item_type=ALBUM, id=1), ListedRelease(item_type=ALBUM, id=2)],
        page=1,
        total_pages=1,
        has_more=False,
    )
    await repo.upsert_release(release(ALBUM, 1, account_id=1))
    await repo.mark_gone(ALBUM, 2)
    await session.commit()

    await SqlAlchemyBandcampRepository(session, clock=lambda: T1).refresh_listing(1)
    await session.commit()

    state = await repo.get_sync_state(1)
    assert state is not None
    assert (state.next_page, state.completed_at) == (1, None)
    # Only the still-stubbed release is due; gone ones stay gone until --force.
    assert await repo.unfetched_releases(1) == []
    await repo.record_listing_page(
        1, [ListedRelease(item_type=ALBUM, id=3)], page=1, total_pages=1, has_more=False
    )
    await session.commit()
    assert [r.id for r in await repo.unfetched_releases(1)] == [3]


async def test_a_refetch_clears_gone(
    repo: SqlAlchemyBandcampRepository, session: AsyncSession
) -> None:
    await repo.upsert_release(release())
    await repo.mark_gone(ALBUM, 10)
    row = await session.get(BandcampReleaseRow, ("album", 10))
    assert row is not None
    assert row.gone_at == T0

    await repo.upsert_release(release())
    await session.commit()
    await session.refresh(row)

    assert row.gone_at is None


async def test_the_listing_of_another_account_is_not_mixed_in(
    repo: SqlAlchemyBandcampRepository,
) -> None:
    await repo.record_listing_page(
        1, [ListedRelease(item_type=ALBUM, id=1)], page=1, total_pages=1, has_more=False
    )
    await repo.record_listing_page(
        2, [ListedRelease(item_type=ALBUM, id=2)], page=1, total_pages=1, has_more=False
    )

    assert [r.id for r in await repo.unfetched_releases(1)] == [1]
    assert [r.id for r in await repo.unfetched_releases(2)] == [2]


async def test_raw_payloads_keep_the_newest_document_per_entity(
    session: AsyncSession,
) -> None:
    clock = [T0]
    repo = SqlAlchemyBandcampRepository(session, clock=lambda: clock[0])

    def raw(body: str, fetched_at: datetime | None) -> BandcampRawPayload:
        return BandcampRawPayload(
            BandcampEntityType.album,
            10,
            BandcampDocument(url="u", body=body, content_type="text/x", fetched_at=fetched_at),
        )

    await repo.upsert_raw_payloads([raw("old", T0)])
    await repo.upsert_raw_payloads([raw("new", None)])
    clock[0] = T1
    await repo.upsert_raw_payloads(
        [
            BandcampRawPayload(BandcampEntityType.track, 10, BandcampDocument(url="u", body="t")),
        ]
    )
    await session.commit()

    rows = (
        (
            await session.execute(
                select(BandcampRawPayloadRow).order_by(BandcampRawPayloadRow.entity_type)
            )
        )
        .scalars()
        .all()
    )
    assert [(r.entity_type, r.body, r.fetched_at) for r in rows] == [
        ("album", "new", T0),
        ("track", "t", T1),
    ]


async def test_account_lookup_by_host_prefers_a_fetched_row(
    repo: SqlAlchemyBandcampRepository, session: AsyncSession
) -> None:
    await repo.upsert_accounts([BandcampAccount(id=1, host="a.example.com", is_stub=True)])
    await repo.upsert_accounts([BandcampAccount(id=2, host="a.example.com", name="Full")])
    await session.commit()

    found = await repo.get_account_by_host("a.example.com")

    assert found is not None
    assert found.id == 2
    assert await repo.get_account_by_host("b.example.com") is None


async def test_account_lookup_by_host_prefers_the_latest_fetch(
    repo: SqlAlchemyBandcampRepository, session: AsyncSession
) -> None:
    # The host moved: account 1 was collected there before account 2.
    await repo.upsert_accounts([BandcampAccount(id=1, host="a.example.com", fetched_at=T0)])
    await repo.upsert_accounts([BandcampAccount(id=2, host="a.example.com", fetched_at=T1)])
    await session.commit()

    found = await repo.get_account_by_host("a.example.com")

    assert found is not None
    assert found.id == 2


async def test_the_unit_of_work_rolls_back_what_was_not_committed(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with SqlAlchemyBandcampUnitOfWork(session_factory) as uow:
        await uow.bandcamp.upsert_accounts([BandcampAccount(id=1, name="Gone")])
    async with SqlAlchemyBandcampUnitOfWork(session_factory) as uow:
        assert await uow.bandcamp.get_account(1) is None
        await uow.bandcamp.upsert_accounts([BandcampAccount(id=1, name="Kept")])
        await uow.commit()
    async with SqlAlchemyBandcampUnitOfWork(session_factory) as uow:
        kept = await uow.bandcamp.get_account(1)
        assert kept is not None
        assert kept.name == "Kept"


async def test_deleting_an_account_cascades(
    repo: SqlAlchemyBandcampRepository, session: AsyncSession
) -> None:
    await repo.upsert_release(release())
    await repo.record_listing_page(
        1, [ListedRelease(item_type=ALBUM, id=10)], page=1, total_pages=1, has_more=False
    )
    await session.commit()

    await session.execute(text("DELETE FROM bandcamp.accounts WHERE id = 1"))
    await session.commit()

    for table in ("releases", "tracks", "release_tags", "account_listings", "sync_state"):
        count = await session.scalar(text(f"SELECT count(*) FROM bandcamp.{table}"))  # noqa: S608
        assert count == 0, table


async def test_account_statuses_summarize_listings_and_missing_releases(
    repo: SqlAlchemyBandcampRepository, session: AsyncSession
) -> None:
    await repo.upsert_accounts(
        [
            BandcampAccount(id=1, name="One", host="one.bandcamp.com", is_label=True),
            BandcampAccount(id=2, name="Stub", is_stub=True),
        ]
    )
    await repo.record_listing_page(
        1,
        [
            ListedRelease(item_type=ALBUM, id=1),
            ListedRelease(item_type=ALBUM, id=2),
            ListedRelease(item_type=ALBUM, id=3),
        ],
        page=1,
        total_pages=1,
        has_more=False,
    )
    await repo.upsert_release(release(ALBUM, 1, account_id=1))
    await repo.mark_gone(ALBUM, 3)
    await session.commit()

    statuses = {row.account_id: row for row in await repo.account_statuses()}

    one = statuses[1]
    assert (one.name, one.host, one.is_label, one.is_stub) == (
        "One",
        "one.bandcamp.com",
        True,
        False,
    )
    assert (one.listed, one.fetched, one.stubs, one.gone) == (3, 1, 1, 1)
    assert one.listing_completed is True
    assert (one.next_page, one.total_pages) == (2, 1)
    stub = statuses[2]
    assert (stub.is_stub, stub.listed, stub.fetched) == (True, 0, 0)


async def test_feature_flag_round_trips_with_the_release(
    repo: SqlAlchemyBandcampRepository, session: AsyncSession
) -> None:
    await repo.upsert_release(release(ALBUM, 11, is_feature=True))
    await session.commit()

    stored = await repo.get_release(ALBUM, 11)

    assert stored is not None
    assert stored.is_feature is True


async def test_a_refetch_keeps_the_feature_marker(
    repo: SqlAlchemyBandcampRepository, session: AsyncSession
) -> None:
    await repo.upsert_release(replace(release(), is_feature=True))
    await repo.upsert_release(release())
    await session.commit()

    stored = await repo.get_release(ALBUM, 10)

    assert stored is not None
    assert stored.is_feature is True
