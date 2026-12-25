"""The library sweep, deepening and label use cases against real Postgres transactions."""

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from tests.app.fakes import (
    FakeLibraryGateway,
)
from uyecat.app.dto import (
    ScrapeRequest,
)
from uyecat.app.scan_library import (
    LibrarySource,
    ScanLibraryUseCase,
    ScanRequest,
)
from uyecat.app.scrape_artist import (
    ScrapeArtistUseCase,
)
from uyecat.app.scrape_label import (
    LabelRequest,
    ScrapeLabelUseCase,
)
from uyecat.domain.models import (
    AlbumGroup,
    EntityType,
    SearchPage,
    TaskEntityRole,
    TaskKind,
    TaskStatus,
)
from uyecat.domain.ports import (
    UnitOfWorkFactory,
)
from uyecat.infra.spotify.refs import (
    parse_artist_ref,
)
from uyecat_tests.factories import (
    ALBUM_ID,
    ARTIST_ID,
    PLAYLIST_ID,
    make_album,
    make_artist,
    make_artist_credit,
    make_link,
    make_playlist,
    make_playlist_track,
    make_track,
    sid,
)
from uyecat_tests.fakes import (
    FakeGateway,
)
from uyemanager.app.deepen import (
    DeepenRequest,
    DeepenUseCase,
)
from uyemanager.infra.db.models import (
    AlbumRow,
    PlaylistRow,
    PlaylistTrackRow,
    TaskEntityRow,
    TaskRow,
    TrackRow,
)

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

OTHER_ALBUM_ID = "0000000000000000000009"


async def count(session: AsyncSession, model: type[object]) -> int:
    return (await session.execute(select(func.count()).select_from(model))).scalar_one()


async def album_roles(session: AsyncSession, task_id: object) -> list[TaskEntityRole]:
    statement = select(TaskEntityRow.role).where(
        TaskEntityRow.task_id == task_id, TaskEntityRow.entity_type == EntityType.album
    )
    return sorted((await session.execute(statement)).scalars().all())


async def test_a_library_sweep_commits_playlists_items_and_counters(
    uow_factory: UnitOfWorkFactory, session: AsyncSession
) -> None:
    library = FakeLibraryGateway(
        playlists=[make_playlist()],
        playlist_items={PLAYLIST_ID: [make_playlist_track(make_track())]},
    )
    use_case = ScanLibraryUseCase(library, uow_factory)

    report = await use_case.execute(ScanRequest(source=LibrarySource.my_playlists))
    again = await use_case.execute(ScanRequest(source=LibrarySource.my_playlists))

    assert report.status is TaskStatus.succeeded
    assert await count(session, PlaylistRow) == 1
    assert await count(session, PlaylistTrackRow) == 1
    task = await session.get_one(TaskRow, report.task_id)
    assert task.status is TaskStatus.succeeded
    assert task.counters["playlists"] == 1
    # The snapshot was committed with the items, so the second run reads nothing.
    assert again.attempt_counters["playlists_skipped"] == 1
    assert library.items_requested == [PLAYLIST_ID]


async def test_deepening_stores_the_artist_under_a_child_task(
    uow_factory: UnitOfWorkFactory, session: AsyncSession
) -> None:
    library = FakeLibraryGateway(followed=[make_artist()])
    await ScanLibraryUseCase(library, uow_factory).execute(
        ScanRequest(source=LibrarySource.followed_artists)
    )
    gateway = FakeGateway(
        artist=make_artist(),
        links=[make_link()],
        albums={ALBUM_ID: make_album()},
        album_tracks={ALBUM_ID: [make_track()]},
    )
    deepen = DeepenUseCase(
        ScrapeArtistUseCase(gateway, uow_factory, parse_reference=parse_artist_ref),
        uow_factory,
    )
    request = DeepenRequest(sources=(TaskKind.followed_artists,))

    report = await deepen.execute(request)
    again = await deepen.execute(request)

    assert report.status is TaskStatus.succeeded
    assert await count(session, AlbumRow) == 1
    assert await count(session, TrackRow) == 1
    task = await session.get_one(TaskRow, report.task_id)
    assert task.status is TaskStatus.succeeded
    assert task.counters["artists"] == 1
    child = await session.get_one(TaskRow, report.child_task_ids[0])
    assert child.parent_id == report.task_id
    assert child.status is TaskStatus.succeeded
    # The completed walk was committed, so nobody is owed one any more.
    assert again.candidates == 0
    assert gateway.album_batches == [[ALBUM_ID]]


def a_chain_of_appearances(length: int) -> tuple[list[str], FakeGateway]:
    """Artists who each appear on a record of the next one."""
    artists = [ARTIST_ID, *(f"{index:022d}" for index in range(1, length))]
    albums = [f"{index:022d}" for index in range(100, 100 + length)]
    gateway = FakeGateway(
        artist=make_artist(),
        links=[
            make_link(
                artist_source_id=sid(artist),
                album_source_id=sid(album),
                album_group=AlbumGroup.appears_on,
            )
            for artist, album in zip(artists, albums, strict=True)
        ],
        albums={
            album: make_album(
                source_id=sid(album),
                artists=(make_artist_credit(source_id=sid(host), name=host),),
            )
            for album, host in zip(albums, [*artists[1:], ARTIST_ID], strict=True)
        },
    )
    return artists, gateway


async def deepen_until_nobody_is_owed(
    gateway: FakeGateway, uow_factory: UnitOfWorkFactory
) -> list[int]:
    """Run the same deepen again and again; return how many artists each run was owed."""
    scrape = ScrapeArtistUseCase(gateway, uow_factory, parse_reference=parse_artist_ref)
    deepen = DeepenUseCase(scrape, uow_factory)
    request = DeepenRequest(
        include_groups=(AlbumGroup.album, AlbumGroup.appears_on), fetch_tracks=False
    )
    owed: list[int] = []
    while not owed or owed[-1]:
        owed.append((await deepen.execute(request)).candidates)
        assert len(owed) < 5, f"the queue feeds itself: {owed}"
    return owed


async def test_deepening_does_not_owe_the_artists_it_finds_itself(
    uow_factory: UnitOfWorkFactory,
) -> None:
    _, gateway = a_chain_of_appearances(6)
    await ScanLibraryUseCase(FakeLibraryGateway(followed=[make_artist()]), uow_factory).execute(
        ScanRequest(source=LibrarySource.followed_artists)
    )

    assert await deepen_until_nobody_is_owed(gateway, uow_factory) == [1, 0]


async def test_deepening_goes_one_step_beyond_an_artist_scraped_by_hand(
    uow_factory: UnitOfWorkFactory,
) -> None:
    artists, gateway = a_chain_of_appearances(6)
    await ScrapeArtistUseCase(gateway, uow_factory, parse_reference=parse_artist_ref).execute(
        ScrapeRequest(
            reference=artists[0], include_groups=(AlbumGroup.appears_on,), fetch_tracks=False
        )
    )

    # The artist itself, walked for other release groups so far, and the one it appears with.
    assert await deepen_until_nobody_is_owed(gateway, uow_factory) == [2, 0]


async def test_a_child_scrape_resumed_by_itself_still_owes_nobody(
    uow_factory: UnitOfWorkFactory, session: AsyncSession
) -> None:
    artists, gateway = a_chain_of_appearances(3)
    await ScanLibraryUseCase(FakeLibraryGateway(followed=[make_artist()]), uow_factory).execute(
        ScanRequest(source=LibrarySource.followed_artists)
    )
    scrape = ScrapeArtistUseCase(gateway, uow_factory, parse_reference=parse_artist_ref)
    groups = (AlbumGroup.album, AlbumGroup.appears_on)
    report = await DeepenUseCase(scrape, uow_factory).execute(
        DeepenRequest(include_groups=groups, fetch_tracks=False)
    )
    async with uow_factory() as uow:
        child = await uow.tasks.get_task(report.child_task_ids[0])
    assert child is not None

    await scrape.execute(
        ScrapeRequest(reference=artists[0], include_groups=groups, fetch_tracks=False),
        existing_task=child,
    )

    assert (await session.get_one(TaskRow, child.id)).parent_id == report.task_id
    assert await deepen_until_nobody_is_owed(gateway, uow_factory) == [0]


async def test_a_label_scrape_commits_confirmed_and_rejected_candidates(
    uow_factory: UnitOfWorkFactory, session: AsyncSession
) -> None:
    gateway = FakeGateway(
        albums={
            ALBUM_ID: make_album(label="Warp"),
            OTHER_ALBUM_ID: make_album(source_id=sid(OTHER_ALBUM_ID), label="Other"),
        },
        album_tracks={ALBUM_ID: [make_track(artists=())]},
        label_hits={"Warp": [SearchPage(source_ids=(sid(ALBUM_ID), sid(OTHER_ALBUM_ID)))]},
    )

    report = await ScrapeLabelUseCase(gateway, uow_factory).execute(
        LabelRequest(label="Warp", fetch_full_tracks=False)
    )

    assert report.status is TaskStatus.succeeded
    assert await count(session, AlbumRow) == 2
    assert await count(session, TrackRow) == 1
    task = await session.get_one(TaskRow, report.task_id)
    assert task.status is TaskStatus.succeeded
    assert (task.counters["confirmed"], task.counters["rejected"]) == (1, 1)
    assert await album_roles(session, report.task_id) == sorted(
        [TaskEntityRole.member, TaskEntityRole.discovered]
    )
