"""Discogs repository against a real database."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from spotify_scraper.domain.discogs import (
    DiscogsArtist,
    DiscogsEntityType,
    DiscogsLabel,
    DiscogsMaster,
    DiscogsRawPayload,
    DiscogsRelease,
    DiscogsTarget,
    ListedMaster,
    ListedRelease,
    ListingPage,
    ReleaseArtist,
    ReleaseFormat,
    ReleaseIdentifier,
    ReleaseLabel,
    ReleaseTrack,
)
from spotify_scraper.infra.db.discogs.models import (
    DiscogsArtistRow,
    DiscogsRawPayloadRow,
    DiscogsReleaseArtistRow,
    DiscogsReleaseIdentifierRow,
    DiscogsReleaseLabelRow,
    DiscogsReleaseRow,
)
from spotify_scraper.infra.db.discogs.repository import SqlAlchemyDiscogsRepository
from spotify_scraper.infra.db.discogs.uow import SqlAlchemyDiscogsUnitOfWork
from spotify_scraper.infra.db.models import ArtistRow

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

T0 = datetime(2026, 1, 1, tzinfo=UTC)
T1 = datetime(2026, 2, 1, tzinfo=UTC)


@pytest.fixture
def repo(session: AsyncSession) -> SqlAlchemyDiscogsRepository:
    return SqlAlchemyDiscogsRepository(session, clock=lambda: T0)


def release(**kwargs: object) -> DiscogsRelease:
    base: dict[str, object] = {
        "id": 10,
        "title": "Album",
        "master_id": 5,
        "country": "UK",
        "released": "1999-05",
        "year": 1999,
        "artists": (ReleaseArtist(name="Band", artist_id=1, join=","),),
        "labels": (ReleaseLabel(name="Lab", label_id=2, catno="LAB 1"),),
        "formats": (ReleaseFormat(name="CD", qty=1, descriptions=("Album", "Reissue")),),
        "identifiers": (ReleaseIdentifier(type="Barcode", value="0 42284 62952 9"),),
        "tracks": (ReleaseTrack(title="One", position="1", duration="3:45"),),
    }
    base.update(kwargs)
    return DiscogsRelease(**base)  # type: ignore[arg-type]


async def test_release_upsert_is_idempotent(
    repo: SqlAlchemyDiscogsRepository, session: AsyncSession
) -> None:
    await repo.upsert_release(release())
    await repo.upsert_release(release())
    await session.commit()

    stored = await repo.get_release(10)
    assert stored is not None
    assert stored.fetched_at == T0
    assert not stored.is_stub
    assert stored.formats[0].descriptions == ("Album", "Reissue")
    assert [t.title for t in stored.tracks] == ["One"]
    assert await session.scalar(select(func.count()).select_from(DiscogsReleaseRow)) == 1
    assert await session.scalar(select(func.count()).select_from(DiscogsReleaseArtistRow)) == 1


async def test_references_become_stubs_and_full_rows_replace_them(
    repo: SqlAlchemyDiscogsRepository,
) -> None:
    await repo.upsert_release(release())

    artist = await repo.get_artist(1)
    assert artist is not None
    assert (artist.name, artist.is_stub, artist.fetched_at) == ("Band", True, None)
    master = await repo.get_master(5)
    assert master is not None
    assert master.is_stub

    await repo.upsert_artists([DiscogsArtist(id=1, name="Band", real_name="Real")])
    artist = await repo.get_artist(1)
    assert artist is not None
    assert (artist.is_stub, artist.real_name, artist.fetched_at) == (False, "Real", T0)


async def test_stubs_never_downgrade_fetched_rows(repo: SqlAlchemyDiscogsRepository) -> None:
    await repo.upsert_artists([DiscogsArtist(id=1, name="Full", profile="p")])
    await repo.upsert_labels([DiscogsLabel(id=2, name="Full label")])
    await repo.upsert_masters([DiscogsMaster(id=5, title="Full master", year=1999)])
    await repo.upsert_release(release(id=10, title="Full release"))

    await repo.upsert_release(
        release(
            id=11,
            artists=(ReleaseArtist(name="Other name", artist_id=1),),
            labels=(ReleaseLabel(name="Other", label_id=2),),
        )
    )
    await repo.record_listing_page(
        DiscogsTarget.artist,
        1,
        [ListedRelease(id=10, title="Listed", year=2000, master_id=5)],
        page=1,
        total_pages=1,
    )
    await repo.upsert_artists([DiscogsArtist(id=1, name="Stub name", is_stub=True)])

    artist = await repo.get_artist(1)
    assert artist is not None
    assert (artist.name, artist.profile, artist.is_stub) == ("Full", "p", False)
    label = await repo.get_label(2)
    assert label is not None
    assert label.name == "Full label"
    master = await repo.get_master(5)
    assert master is not None
    assert (master.title, master.is_stub) == ("Full master", False)
    stored = await repo.get_release(10)
    assert stored is not None
    assert (stored.title, stored.year, stored.is_stub) == ("Full release", 1999, False)


async def test_stub_refines_stub_but_keeps_known_name(repo: SqlAlchemyDiscogsRepository) -> None:
    await repo.upsert_artists([DiscogsArtist(id=1, name="", is_stub=True)])
    await repo.upsert_artists([DiscogsArtist(id=1, name="Named", is_stub=True)])
    await repo.upsert_artists([DiscogsArtist(id=1, name="", is_stub=True)])

    artist = await repo.get_artist(1)
    assert artist is not None
    assert artist.name == "Named"


async def test_children_are_replaced_not_accumulated(
    repo: SqlAlchemyDiscogsRepository, session: AsyncSession
) -> None:
    await repo.upsert_release(release())
    await repo.upsert_release(
        release(
            artists=(),
            labels=(ReleaseLabel(name="New", label_id=3, catno="N 1"),),
            tracks=(ReleaseTrack(title="A"), ReleaseTrack(title="B", duration="bad")),
        )
    )

    stored = await repo.get_release(10)
    assert stored is not None
    assert stored.artists == ()
    assert [(x.label_id, x.catno) for x in stored.labels] == [(3, "N 1")]
    assert [t.title for t in stored.tracks] == ["A", "B"]
    assert await session.scalar(select(func.count()).select_from(DiscogsReleaseLabelRow)) == 1


async def test_duplicate_credits_and_labels_with_two_catnos_survive(
    repo: SqlAlchemyDiscogsRepository,
) -> None:
    await repo.upsert_release(
        release(
            artists=(
                ReleaseArtist(name="Same", artist_id=1),
                ReleaseArtist(name="Same", artist_id=1, role="Mixed By", is_extra=True),
            ),
            labels=(
                ReleaseLabel(name="Lab", label_id=2, catno="A 1"),
                ReleaseLabel(name="Lab", label_id=2, catno="B 2"),
            ),
        )
    )

    stored = await repo.get_release(10)
    assert stored is not None
    assert [(a.artist_id, a.role, a.is_extra) for a in stored.artists] == [
        (1, "", False),
        (1, "Mixed By", True),
    ]
    assert [x.catno for x in stored.labels] == ["A 1", "B 2"]


async def test_credit_without_artist_id_keeps_its_name(
    repo: SqlAlchemyDiscogsRepository, session: AsyncSession
) -> None:
    await repo.upsert_release(
        release(
            artists=(
                ReleaseArtist(name="Unknown Artist", artist_id=0),
                ReleaseArtist(name="Nobody", artist_id=None),
            ),
            labels=(ReleaseLabel(name="Not On Label", label_id=0, catno="none"),),
        )
    )

    stored = await repo.get_release(10)
    assert stored is not None
    assert [(a.name, a.artist_id) for a in stored.artists] == [
        ("Unknown Artist", None),
        ("Nobody", None),
    ]
    assert stored.labels[0].label_id is None
    assert await session.scalar(select(func.count()).select_from(DiscogsArtistRow)) == 0


async def test_barcode_is_normalized_and_only_for_barcode_identifiers(
    repo: SqlAlchemyDiscogsRepository, session: AsyncSession
) -> None:
    await repo.upsert_release(
        release(
            identifiers=(
                ReleaseIdentifier(type="Barcode", value="0042284629529"),
                ReleaseIdentifier(type="Matrix / Runout", value="0042284629529"),
                ReleaseIdentifier(type="Barcode", value="not a code"),
                ReleaseIdentifier(type="Barcode", value=""),
            )
        )
    )
    await repo.upsert_release(
        release(id=11, identifiers=(ReleaseIdentifier(type="Barcode", value="042284629529"),))
    )

    rows = (
        await session.execute(
            select(
                DiscogsReleaseIdentifierRow.release_id,
                DiscogsReleaseIdentifierRow.value,
                DiscogsReleaseIdentifierRow.barcode_normalized,
            ).order_by(DiscogsReleaseIdentifierRow.release_id, DiscogsReleaseIdentifierRow.position)
        )
    ).all()
    assert [r.barcode_normalized for r in rows] == ["42284629529", None, None, None, "42284629529"]
    assert rows[0].value == "0042284629529"


async def test_label_parent_is_stubbed_and_self_parent_ignored(
    repo: SqlAlchemyDiscogsRepository,
) -> None:
    await repo.upsert_labels(
        [
            DiscogsLabel(id=2, name="Child", parent_label_id=9, parent_label_name="Parent"),
            DiscogsLabel(id=3, name="Loop", parent_label_id=3),
        ]
    )

    child = await repo.get_label(2)
    assert child is not None
    assert (child.parent_label_id, child.parent_label_name) == (9, "Parent")
    parent = await repo.get_label(9)
    assert parent is not None
    assert parent.is_stub
    loop = await repo.get_label(3)
    assert loop is not None
    assert loop.parent_label_id is None


async def test_stub_without_fetched_at_is_the_only_allowed_null(session: AsyncSession) -> None:
    with pytest.raises(IntegrityError):
        await session.execute(
            text("INSERT INTO discogs.artists (id, is_stub, fetched_at) VALUES (1, false, NULL)")
        )
    await session.rollback()


async def test_listing_resume_state_and_unfetched_releases(
    repo: SqlAlchemyDiscogsRepository,
) -> None:
    assert await repo.get_sync_state(DiscogsTarget.artist, 1) is None

    await repo.record_listing_page(
        DiscogsTarget.artist,
        1,
        [ListedRelease(id=10, title="A", year=1999), ListedRelease(id=11, title="B")],
        page=1,
        total_pages=2,
    )
    state = await repo.get_sync_state(DiscogsTarget.artist, 1)
    assert state is not None
    assert (state.next_page, state.total_pages, state.completed_at) == (2, 2, None)
    assert await repo.unfetched_release_ids(DiscogsTarget.artist, 1) == [10, 11]

    await repo.upsert_release(release(id=10))
    assert await repo.unfetched_release_ids(DiscogsTarget.artist, 1) == [11]
    assert await repo.unfetched_release_ids(DiscogsTarget.artist, 1, limit=0) == []
    # Another target's listing and the label namespace are separate.
    assert await repo.unfetched_release_ids(DiscogsTarget.label, 1) == []

    await repo.record_listing_page(
        DiscogsTarget.artist, 1, [ListedRelease(id=11), ListedRelease(id=12)], page=2, total_pages=2
    )
    state = await repo.get_sync_state(DiscogsTarget.artist, 1)
    assert state is not None
    assert state.completed_at == T0
    assert state.started_at is not None
    assert await repo.unfetched_release_ids(DiscogsTarget.artist, 1) == [11, 12]

    await repo.reset_sync_state(DiscogsTarget.artist, 1)
    state = await repo.get_sync_state(DiscogsTarget.artist, 1)
    assert state is not None
    assert (state.next_page, state.total_pages, state.completed_at) == (1, None, None)


async def test_raw_payload_keeps_latest_per_endpoint(
    repo: SqlAlchemyDiscogsRepository, session: AsyncSession
) -> None:
    payload = DiscogsRawPayload(DiscogsEntityType.release, 10, "/releases/10", {"v": 1})
    await repo.upsert_raw_payloads([payload])
    await repo.upsert_raw_payloads(
        [DiscogsRawPayload(DiscogsEntityType.release, 10, "/releases/10", {"v": 2}, fetched_at=T1)]
    )

    rows = (await session.scalars(select(DiscogsRawPayloadRow))).all()
    assert [(r.payload, r.fetched_at) for r in rows] == [({"v": 2}, T1)]


async def test_discogs_writes_leave_spotify_tables_alone(
    repo: SqlAlchemyDiscogsRepository, session: AsyncSession
) -> None:
    before = await session.scalar(select(func.count()).select_from(ArtistRow))
    await repo.upsert_release(release())
    await repo.upsert_artists([DiscogsArtist(id=1, name="Band")])

    assert await session.scalar(select(func.count()).select_from(ArtistRow)) == before == 0


async def test_unit_of_work_rolls_back_uncommitted_writes(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with SqlAlchemyDiscogsUnitOfWork(session_factory) as uow:
        await uow.discogs.upsert_artists([DiscogsArtist(id=1, name="Gone")])
    async with SqlAlchemyDiscogsUnitOfWork(session_factory) as uow:
        assert await uow.discogs.get_artist(1) is None
        await uow.discogs.upsert_artists([DiscogsArtist(id=1, name="Kept")])
        await uow.commit()
    async with SqlAlchemyDiscogsUnitOfWork(session_factory) as uow:
        kept = await uow.discogs.get_artist(1)
        assert kept is not None
        assert kept.name == "Kept"


async def test_master_versions_progress_and_gone_are_recorded(
    repo: SqlAlchemyDiscogsRepository, session: AsyncSession
) -> None:
    target = DiscogsTarget.artist
    await repo.record_listing_page(
        target,
        1,
        [],
        page=1,
        total_pages=1,
        masters=[ListedMaster(id=5, title="M", role="Main"), ListedMaster(id=6, role="Main")],
    )
    assert [(m.id, m.next_page, m.role) for m in await repo.pending_masters(target, 1)] == [
        (5, 1, "Main"),
        (6, 1, "Main"),
    ]
    assert await repo.unfetched_release_ids(target, 1) == []  # a master is not a release

    await repo.record_master_versions_page(
        target,
        1,
        5,
        ListingPage(page=1, total_pages=2, releases=(ListedRelease(id=50),)),
        role="Main",
    )
    pending = await repo.pending_masters(target, 1)
    assert [(m.id, m.next_page) for m in pending] == [(5, 2), (6, 1)]
    await repo.record_master_versions_page(
        target, 1, 5, ListingPage(page=2, total_pages=2, releases=(ListedRelease(id=51),))
    )
    await repo.mark_gone(DiscogsEntityType.master, 6)
    assert await repo.pending_masters(target, 1) == []
    assert await repo.unfetched_release_ids(target, 1) == [50, 51]
    edition = await repo.get_release(50)
    assert edition is not None
    assert edition.master_id == 5

    await repo.mark_gone(DiscogsEntityType.release, 50)
    assert await repo.unfetched_release_ids(target, 1) == [51]

    await repo.reset_sync_state(target, 1)  # --force: everything is due again
    assert [m.id for m in await repo.pending_masters(target, 1)] == [5, 6]
    assert await repo.unfetched_release_ids(target, 1) == [50, 51]
    await session.commit()


async def test_a_fetched_release_is_due_again_only_after_a_forced_reset(
    repo: SqlAlchemyDiscogsRepository, session: AsyncSession
) -> None:
    target = DiscogsTarget.label
    await repo.record_listing_page(target, 2, [ListedRelease(id=10)], page=1, total_pages=1)
    await repo.upsert_release(release(id=10))
    assert await repo.unfetched_release_ids(target, 2) == []

    later = SqlAlchemyDiscogsRepository(session, clock=lambda: T1)
    await later.reset_sync_state(target, 2)
    assert await later.unfetched_release_ids(target, 2) == [10]
    await session.commit()


async def test_only_releases_and_masters_can_be_marked_gone(
    repo: SqlAlchemyDiscogsRepository,
) -> None:
    with pytest.raises(ValueError, match="only releases and masters"):
        await repo.mark_gone(DiscogsEntityType.artist, 1)
