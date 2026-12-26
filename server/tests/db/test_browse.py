"""What the interface reads, against a real database."""

import asyncio
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import delete, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from tests.db.test_catalog_build import (
    Build,
    Factory,
    build,
    seed_three_sources,
    spotify_album,
)
from uyecat.app.scan_library import (
    LISTED_AT,
)
from uyecat.domain.models import (
    DataSource,
    EntityType,
    TaskEntityRole,
    TaskKind,
    TaskStatus,
)
from uyecat_tests.factories import (
    make_artist,
    make_playlist,
    make_track,
    sid,
)
from uyemanager.app.browse import (
    BrowseCatalogUseCase,
    BrowseLibraryUseCase,
)
from uyemanager.app.decide import (
    DecideMatchUseCase,
    ListDecisionsUseCase,
    ReviewMatchesUseCase,
)
from uyemanager.domain.browse import (
    ArtistLibrary,
    Collected,
    CollectionState,
    EntryFilter,
    EntryNotFoundError,
    EntrySort,
    InvalidCursorError,
    Page,
    ReleaseFilter,
    ReleaseSort,
)
from uyemanager.domain.catalog import (
    CatalogKind,
    CatalogSource,
    CreditRole,
    Decision,
    ReleaseType,
)
from uyemanager.infra.db.bandcamp.models import (
    BandcampRawPayloadRow,
)
from uyemanager.infra.db.browse.uow import (
    SqlAlchemyBrowseUnitOfWork,
)
from uyemanager.infra.db.catalog.models import (
    CatalogArtistLinkRow,
    CatalogArtistRow,
    CatalogGroupRow,
    CatalogLabelRow,
    CatalogReleaseRow,
    CatalogTrackRow,
)
from uyemanager.infra.db.catalog.uow import (
    SqlAlchemyCatalogUnitOfWork,
)
from uyemanager.infra.db.discogs.models import (
    DiscogsRawPayloadRow,
    DiscogsReleaseRow,
)
from uyemanager.infra.db.engine import (
    create_session_factory,
)
from uyemanager.infra.db.models import (
    AlbumRow,
    ArtistExternalIdRow,
    ArtistRow,
    PlaylistRow,
    PlaylistTrackRow,
    RawPayloadRow,
    TaskEntityRow,
    TaskRow,
    TrackExternalIdRow,
)
from uyemanager.infra.db.repository_set import (
    SqlAlchemyRepositories,
)

__all__ = ["build"]

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

S, D, B = CatalogSource.spotify, CatalogSource.discogs, CatalogSource.bandcamp
WHEN = datetime(2026, 1, 1, tzinfo=UTC)
NOBODY = EntryFilter()
ANYTHING = ReleaseFilter()


def catalog_of(factory: Factory) -> BrowseCatalogUseCase:
    return BrowseCatalogUseCase(lambda: SqlAlchemyBrowseUnitOfWork(factory))


def library_of(factory: Factory) -> BrowseLibraryUseCase:
    return BrowseLibraryUseCase(lambda: SqlAlchemyBrowseUnitOfWork(factory))


async def names(catalog: BrowseCatalogUseCase, kind: CatalogKind, **where: Any) -> list[str]:  # noqa: ANN401
    page = await catalog.entries(kind, EntryFilter(**where), EntrySort.name, cursor=None, limit=50)
    return [item.entry.name for item in page.items]


async def titles(catalog: BrowseCatalogUseCase, **where: Any) -> list[str]:  # noqa: ANN401
    page = await catalog.releases(ReleaseFilter(**where), ReleaseSort.name, cursor=None, limit=50)
    return [item.title for item in page.items]


async def test_everything_is_empty_before_the_first_build(session_factory: Factory) -> None:
    catalog, library = catalog_of(session_factory), library_of(session_factory)

    for kind in (CatalogKind.artist, CatalogKind.label):
        for sort in EntrySort:
            page = await catalog.entries(kind, NOBODY, sort, cursor=None, limit=5)
            assert page == Page([], None) or page == Page((), None)
    assert not (await catalog.releases(ANYTHING, ReleaseSort.year, cursor=None, limit=5)).items
    assert not (await catalog.tracks("a", cursor=None, limit=5)).items
    found = await catalog.search("burial", limit=5)
    assert not [*found.artists, *found.labels, *found.releases, *found.tracks]
    assert (await library.summary()).followed_artists == 0
    for page_of in (library.followed, library.albums, library.tracks, library.playlists):
        assert not (await page_of(cursor=None, limit=5)).items
    assert (await catalog.statistics()).database_bytes > 0
    with pytest.raises(EntryNotFoundError):
        await catalog.entry(CatalogKind.artist, 1)
    with pytest.raises(EntryNotFoundError):
        await catalog.release(1)
    with pytest.raises(EntryNotFoundError):
        await catalog.track(1)
    with pytest.raises(EntryNotFoundError):
        await catalog.collaborators(1, cursor=None, limit=5)
    with pytest.raises(EntryNotFoundError):
        await catalog.label_artists(1, cursor=None, limit=5)
    with pytest.raises(EntryNotFoundError):
        await library.playlist("nothing")


async def test_artists_of_three_sources(
    session: AsyncSession, session_factory: Factory, build: Build
) -> None:
    await seed_three_sources(session)
    await build()
    catalog = catalog_of(session_factory)

    assert "Burial" in await names(catalog, CatalogKind.artist)
    assert await names(catalog, CatalogKind.artist, query="bur") == ["Burial"]
    assert await names(catalog, CatalogKind.artist, query="urial") == []
    assert "Burial" in await names(catalog, CatalogKind.artist, source=D)
    assert "Burial" in await names(catalog, CatalogKind.artist, collected=Collected.none)
    assert await names(catalog, CatalogKind.artist, collected=Collected.all) == []
    assert await names(catalog, CatalogKind.artist, collected=Collected.some) == []
    assert await names(catalog, CatalogKind.artist, library=ArtistLibrary.followed) == []
    for sort in EntrySort:
        assert (
            await catalog.entries(CatalogKind.artist, NOBODY, sort, cursor=None, limit=50)
        ).items

    burial = (await catalog.search("burial", limit=5)).artists[0]
    assert burial.id is not None
    assert burial.sources == (S, D, B)
    assert burial.discogs_fetched_at is not None

    detail = await catalog.entry(CatalogKind.artist, burial.id)
    assert {link.key.source for link in detail.facts.links} == {S, D, B}
    assert all(link.name for link in detail.facts.links)
    assert detail.facts.release_counts[ReleaseType.album] >= 1
    assert {found.source for found in detail.completeness} == {S, D, B}
    # Releases are known by each source, however they were collected.
    assert all(detail.facts.known[source] >= 1 for source in (S, D, B))
    listed = await catalog.entries(
        CatalogKind.artist, EntryFilter(query="burial"), EntrySort.name, cursor=None, limit=5
    )
    assert {c.source: c.known for c in listed.items[0].coverage} == detail.facts.known
    collaborators = await catalog.collaborators(burial.id, cursor=None, limit=50)
    assert all(item.shared_releases or item.shared_tracks for item in collaborators.items)
    assert await catalog.lookup(CatalogKind.artist, "discogs:77") == burial.id
    with pytest.raises(EntryNotFoundError):
        await catalog.lookup(CatalogKind.artist, "discogs:123456")


async def test_labels_and_their_releases(
    session: AsyncSession, session_factory: Factory, build: Build
) -> None:
    await seed_three_sources(session)
    await build()
    catalog = catalog_of(session_factory)

    label = await catalog.lookup(CatalogKind.label, "discogs:9")
    assert await names(catalog, CatalogKind.label, query="hyperdub")
    assert await names(catalog, CatalogKind.label, library=ArtistLibrary.saved) == []
    detail = await catalog.entry(CatalogKind.label, label)
    assert detail.facts.release_counts
    assert detail.facts.links
    assert detail.facts.known
    artists = await catalog.label_artists(label, cursor=None, limit=50)
    assert "Burial" in [item.entry.name for item in artists.items]
    assert "Untrue" in await titles(catalog, label_id=label)


async def test_releases_are_filtered_and_described(
    session: AsyncSession, session_factory: Factory, build: Build
) -> None:
    await seed_three_sources(session)
    session.add_all(
        [
            BandcampRawPayloadRow(
                entity_type="album",
                entity_id=500,
                url="https://h.example.com/untrue",
                content_type="text/html",
                body='<script type="application/ld+json">{"name": "Untrue"}</script>',
                fetched_at=WHEN,
            ),
            DiscogsRawPayloadRow(
                entity_type="release",
                entity_id=1,
                endpoint="/releases/1",
                payload={"id": 1},
                fetched_at=WHEN,
            ),
            DiscogsRawPayloadRow(
                entity_type="release",
                entity_id=2,
                endpoint="/releases/2",
                payload={"notes": "x" * 2_000_000},
                fetched_at=WHEN,
            ),
        ]
    )
    await session.commit()
    await build()
    catalog = catalog_of(session_factory)
    burial = await catalog.lookup(CatalogKind.artist, "discogs:77")

    assert await titles(catalog, query="untr") == ["Untrue"]
    assert "Untrue" in await titles(catalog, source=B)
    assert await titles(catalog, saved=True) == []
    assert "Untrue" in await titles(catalog, saved=False)
    assert "Untrue" not in await titles(catalog, type=ReleaseType.single)
    assert "Street Halo" in await titles(catalog, year_from=2011, year_to=2011)
    assert "Untrue" not in await titles(catalog, year_from=2011)
    assert "Untrue" in await titles(catalog, artist_id=burial, role=CreditRole.main)
    assert "Untrue" not in await titles(catalog, artist_id=burial, role=CreditRole.appearance)
    for sort in ReleaseSort:
        assert (await catalog.releases(ANYTHING, sort, cursor=None, limit=50)).items

    untrue = await catalog.lookup(CatalogKind.group, "discogs:master:5")
    detail = await catalog.release(untrue)
    assert detail.release.sources == (S, D, B)
    assert detail.release.editions == len(detail.editions) >= 2
    records = [record for edition in detail.editions for record in edition.records]
    assert {record.key.source for record in records} == {S, D, B}
    assert any(record.tracks for record in records)
    assert any(credit.role == "Mastered By" for record in records for credit in record.credits)
    assert all(e.discogs_fetched_at for e in detail.editions if D in e.sources)
    assert any(link.decide for link in detail.links)

    (raw,) = await catalog.raw(CatalogKind.release, "discogs:1")
    assert (raw.data, raw.truncated, raw.fetched_at) == ({"id": 1}, False, WHEN)
    (large,) = await catalog.raw(CatalogKind.release, "discogs:2")
    assert (large.data, large.truncated) == (None, True)
    (page,) = await catalog.raw(CatalogKind.release, "bandcamp:album:500")
    assert page.data == {"ld_json": [{"name": "Untrue"}]}
    with pytest.raises(EntryNotFoundError):
        await catalog.raw(CatalogKind.release, "discogs:3")


async def test_tracks_and_search(
    session: AsyncSession, session_factory: Factory, build: Build
) -> None:
    await seed_three_sources(session)
    await build()
    catalog = catalog_of(session_factory)

    everything = await catalog.tracks(None, cursor=None, limit=200)
    rare = await catalog.tracks("rare dub", cursor=None, limit=10)

    assert len(everything.items) > len(rare.items) > 0
    detail = await catalog.track(rare.items[0].id)
    assert detail.sources
    assert detail.appearances
    found = await catalog.search("untrue", limit=5)
    assert [release.title for release in found.releases] == ["Untrue"]
    assert (await catalog.search("rare", limit=5)).tracks
    assert not (await catalog.search("!!!", limit=5)).artists
    stats = await catalog.statistics()
    assert stats.records[CatalogKind.artist][D] >= 1
    assert any(table.schema == "catalog" for table in stats.tables)
    assert stats.entries.artists == len(await names(catalog, CatalogKind.artist))
    assert stats.entries.releases >= 1


async def walk(page_of: Any, key: Any, between: Any = None) -> list[int]:  # noqa: ANN401
    """Read a list two at a time, adding rows after the first page."""
    seen: list[int] = []
    cursor = None
    while True:
        page = await page_of(cursor=cursor, limit=2)
        seen += [key(item) for item in page.items]
        if between and cursor is None:
            await between()
        if not (cursor := page.next_cursor):
            return seen


async def test_pages_neither_repeat_nor_skip_while_rows_are_added(
    session: AsyncSession, session_factory: Factory
) -> None:
    catalog = catalog_of(session_factory)
    # Twice each name, so that only the id tells rows apart.
    letters = ["b", "d", "f", "h", "j", "l"]

    async def add(names_: Sequence[str]) -> None:
        for name in [*names_, *names_]:
            session.add(CatalogArtistRow(name=name, added_at=WHEN))
            session.add(CatalogGroupRow(title=name, type="album", added_at=WHEN))
        await session.commit()

    await add(letters)
    for sort in EntrySort:

        async def entries(sort: EntrySort = sort, **paging: Any) -> Any:  # noqa: ANN401
            return await catalog.entries(CatalogKind.artist, NOBODY, sort, **paging)

        before = [item.entry.id for item in (await entries(cursor=None, limit=200)).items]
        seen = await walk(entries, lambda item: item.entry.id, lambda: add(["a", "z"]))
        assert len(seen) == len(set(seen))
        assert set(before) <= set(seen)
    for sort_ in ReleaseSort:

        async def releases(sort: ReleaseSort = sort_, **paging: Any) -> Any:  # noqa: ANN401
            return await catalog.releases(ANYTHING, sort, **paging)

        before = [item.id for item in (await releases(cursor=None, limit=200)).items]
        seen = await walk(releases, lambda item: item.id, lambda: add(["a", "z"]))
        assert len(seen) == len(set(seen))
        assert set(before) <= set(seen)


async def test_a_cursor_serves_the_list_and_order_that_gave_it(
    session: AsyncSession, session_factory: Factory
) -> None:
    for name in "abc":
        session.add(CatalogArtistRow(name=name, added_at=WHEN))
    await session.commit()
    catalog = catalog_of(session_factory)

    page = await catalog.entries(CatalogKind.artist, NOBODY, EntrySort.name, cursor=None, limit=1)

    for cursor, kind, sort in (
        (page.next_cursor, CatalogKind.artist, EntrySort.added),
        (page.next_cursor, CatalogKind.label, EntrySort.name),
        ("nonsense", CatalogKind.artist, EntrySort.name),
        ("W10", CatalogKind.artist, EntrySort.name),
    ):
        with pytest.raises(InvalidCursorError):
            await catalog.entries(kind, NOBODY, sort, cursor=cursor, limit=1)


async def test_reads_go_on_while_a_build_writes(
    session: AsyncSession, session_factory: Factory, build: Build
) -> None:
    await seed_three_sources(session)
    await build()
    catalog = catalog_of(session_factory)
    before = await names(catalog, CatalogKind.artist)

    async with session_factory() as writer:
        # What a build does before it commits.
        await writer.execute(update(CatalogArtistRow).values(name="Renamed"))
        await writer.execute(delete(CatalogArtistLinkRow))
        await writer.execute(delete(CatalogTrackRow))
        await writer.execute(delete(CatalogReleaseRow))
        await writer.execute(insert(CatalogLabelRow).values(name="New", added_at=WHEN))
        async with asyncio.timeout(10):
            assert await names(catalog, CatalogKind.artist) == before
            assert "New" not in await names(catalog, CatalogKind.label)
            assert (await catalog.tracks(None, cursor=None, limit=5)).items
        await writer.rollback()


async def seed_library(session: AsyncSession) -> dict[str, str]:
    """Follow one artist, save one album and one track, own one playlist."""
    repositories = SqlAlchemyRepositories(session)
    ids = {"artist": "1" * 22, "album": "2" * 22, "track": "3" * 22, "playlist": "4" * 22}
    await spotify_album(session, ids["album"], "Untrue", f"{ids['artist']}=Burial")
    await repositories.catalog.upsert_artists(
        [make_artist(source_id=sid(ids["artist"]), name="Burial")]
    )
    await repositories.catalog.upsert_tracks(
        [make_track(source_id=sid(ids["track"]), album_source_id=sid(ids["album"]))]
    )
    await repositories.catalog.upsert_playlists(
        [make_playlist(source_id=sid(ids["playlist"]), name="On Repeat")]
    )
    album = await session.scalar(select(AlbumRow.id))
    track = await session.scalar(select(TrackExternalIdRow.track_id))
    artist = await session.scalar(select(ArtistExternalIdRow.artist_id))
    playlist = await session.scalar(select(PlaylistRow.id))
    session.add(PlaylistTrackRow(playlist_id=playlist, position=0, track_id=track, is_local=False))
    for kind, entity_type, entity_id in (
        (TaskKind.followed_artists, EntityType.artist, artist),
        (TaskKind.saved_albums, EntityType.album, album),
        (TaskKind.saved_tracks, EntityType.track, track),
        (TaskKind.my_playlists, EntityType.playlist, playlist),
    ):
        task = uuid4()
        session.add(
            TaskRow(
                id=task,
                source="spotify",
                kind=kind,
                status=TaskStatus.succeeded,
                started_at=WHEN,
                params={},
                counters={},
            )
        )
        await session.flush()
        session.add(
            TaskEntityRow(
                task_id=task,
                entity_type=entity_type,
                entity_id=entity_id,
                role=TaskEntityRole.member,
                first_seen_at=WHEN,
                last_seen_at=WHEN,
                added_at=WHEN + timedelta(days=1),
            )
        )
    await session.commit()
    return ids


async def test_the_library_and_what_it_is_to_the_catalog(
    session: AsyncSession, session_factory: Factory, build: Build
) -> None:
    ids = await seed_library(session)
    await build()
    catalog, library = catalog_of(session_factory), library_of(session_factory)

    summary = await library.summary()
    followed = (await library.followed(cursor=None, limit=5)).items[0]
    album = (await library.albums(cursor=None, limit=5)).items[0]
    track = (await library.tracks(cursor=None, limit=5)).items[0]
    playlist = (await library.playlists(cursor=None, limit=5)).items[0]
    listed = (await library.playlist_tracks(ids["playlist"], cursor=None, limit=5)).items

    assert (summary.followed_artists, summary.saved_albums, summary.saved_tracks) == (1, 1, 1)
    assert summary.playlists == 1
    assert followed.artist_id is not None
    assert followed.since == WHEN + timedelta(days=1)
    assert album.group_id is not None
    assert album.artists == ("Burial",)
    assert track.spotify_id == ids["track"]
    assert playlist.name == "On Repeat"
    assert await library.playlist(ids["playlist"]) == playlist
    assert [(item.spotify_id, item.position) for item in listed] == [(ids["track"], 0)]
    assert await names(catalog, CatalogKind.artist, library=ArtistLibrary.followed) == ["Burial"]
    assert "Burial" in await names(catalog, CatalogKind.artist, library=ArtistLibrary.saved)
    assert await titles(catalog, saved=True) == ["Untrue"]
    detail = await catalog.entry(CatalogKind.artist, followed.artist_id)
    assert detail.facts.library.followed
    assert detail.facts.library.saved_albums == 1
    assert detail.completeness[0].state is not CollectionState.unlinked
    release = await catalog.release(album.group_id)
    assert release.release.saved

    for entity_type, row, endpoint in (
        (EntityType.album, AlbumRow, "/albums"),
        (EntityType.artist, ArtistRow, "/artists"),
    ):
        session.add(
            RawPayloadRow(
                source=DataSource.spotify,
                entity_type=entity_type,
                entity_id=await session.scalar(select(row.id)),
                endpoint=endpoint,
                payload={"name": endpoint},
                fetched_at=WHEN,
            )
        )
    await session.commit()
    for kind, key, endpoint in (
        (CatalogKind.release, ids["album"], "/albums"),
        (CatalogKind.group, ids["album"], "/albums"),
        (CatalogKind.artist, ids["artist"], "/artists"),
    ):
        (raw,) = await catalog.raw(kind, f"spotify:{key}")
        assert raw.data == {"name": endpoint}
    for kind, text_ in (
        (CatalogKind.label, "spotify:Hyperdub"),
        (CatalogKind.label, "bandcamp:name:Hyperdub"),
        (CatalogKind.label, "bandcamp:account:1"),
        (CatalogKind.artist, "bandcamp:1:burial"),
    ):
        with pytest.raises(EntryNotFoundError):
            await catalog.raw(kind, text_)


async def scan(
    session: AsyncSession,
    kind: TaskKind,
    seen: dict[EntityType, Sequence[int]],
    *,
    day: int,
    status: TaskStatus = TaskStatus.succeeded,
    params: dict[str, Any] | None = None,
) -> None:
    """Store a run that began on *day* and saw these items."""
    task, at = uuid4(), WHEN + timedelta(days=day)
    session.add(
        TaskRow(
            id=task,
            source="spotify",
            kind=kind,
            status=status,
            started_at=at,
            params=params or {},
            counters={},
        )
    )
    await session.flush()
    for entity_type, ids in seen.items():
        for entity_id in ids:
            session.add(
                TaskEntityRow(
                    task_id=task,
                    entity_type=entity_type,
                    entity_id=entity_id,
                    role=TaskEntityRole.member,
                    first_seen_at=at,
                    last_seen_at=at,
                )
            )
    await session.commit()


async def test_what_left_the_library_is_told_apart(
    session: AsyncSession, session_factory: Factory, build: Build
) -> None:
    ids = await seed_library(session)
    await build()
    catalog, library = catalog_of(session_factory), library_of(session_factory)
    album = await session.scalar(select(AlbumRow.id))
    assert album is not None

    # Runs that stopped half way, or failed, take nothing away.
    for status in (TaskStatus.partial, TaskStatus.failed):
        await scan(session, TaskKind.saved_albums, {}, day=2, status=status)
    assert (await library.summary()).saved_albums == 1

    # Complete scans that no longer saw anything.
    for kind in (TaskKind.followed_artists, TaskKind.saved_albums, TaskKind.saved_tracks):
        await scan(session, kind, {}, day=3)
    await scan(session, TaskKind.my_playlists, {}, day=3)

    summary = await library.summary()
    assert (summary.followed_artists, summary.saved_albums, summary.saved_tracks) == (0, 0, 0)
    assert (summary.former_followed_artists, summary.former_saved_albums) == (1, 1)
    assert (summary.former_saved_tracks, summary.former_playlists) == (1, 1)
    for page_of in (library.followed, library.albums, library.tracks, library.playlists):
        assert not (await page_of(cursor=None, limit=5)).items
        assert len((await page_of(past=True, cursor=None, limit=5)).items) == 1
    for wanted in (ArtistLibrary.followed, ArtistLibrary.saved):
        assert await names(catalog, CatalogKind.artist, library=wanted) == []
    assert await names(catalog, CatalogKind.artist, library=ArtistLibrary.former) == ["Burial"]
    assert await titles(catalog, saved=True) == []
    assert await titles(catalog, saved_before=True) == ["Untrue"]
    page = await catalog.entries(CatalogKind.artist, NOBODY, EntrySort.name, cursor=None, limit=5)
    relation = page.items[0].library
    assert (relation.followed, relation.followed_before, relation.saved_albums_before) == (
        False,
        True,
        1,
    )
    assert await library.playlist(ids["playlist"]) is not None

    # A later run that did not finish adds what it saw and takes nothing back.
    await scan(
        session,
        TaskKind.saved_albums,
        {EntityType.album: [album]},
        day=4,
        status=TaskStatus.partial,
    )
    assert (await library.summary()).saved_albums == 1
    assert await names(catalog, CatalogKind.artist, library=ArtistLibrary.saved) == ["Burial"]
    assert await names(catalog, CatalogKind.artist, library=ArtistLibrary.former) == []


async def test_a_listing_read_to_its_end_counts_though_a_playlist_could_not_be_read(
    session: AsyncSession, session_factory: Factory
) -> None:
    await seed_library(session)
    library = library_of(session_factory)

    await scan(
        session,
        TaskKind.my_playlists,
        {},
        day=3,
        status=TaskStatus.partial,
        params={LISTED_AT: (WHEN + timedelta(days=3)).isoformat()},
    )

    assert not (await library.playlists(cursor=None, limit=5)).items


async def test_a_scan_of_own_playlists_alone_keeps_those_of_others(
    session: AsyncSession, session_factory: Factory
) -> None:
    repositories = SqlAlchemyRepositories(session)
    await repositories.catalog.upsert_playlists(
        [
            make_playlist(source_id=sid(letter * 22), name=name, owner_id=owner)
            for letter, name, owner in (
                ("a", "Kept", "me"),
                ("b", "Gone", "me"),
                ("c", "Theirs", "x"),
            )
        ]
    )
    stored = dict((await session.execute(select(PlaylistRow.name, PlaylistRow.id))).tuples().all())
    await scan(session, TaskKind.my_playlists, {EntityType.playlist: list(stored.values())}, day=0)
    await scan(
        session,
        TaskKind.my_playlists,
        {EntityType.playlist: [stored["Kept"]]},
        day=1,
        params={"owned_only": True},
    )
    library = library_of(session_factory)

    current = (await library.playlists(cursor=None, limit=5)).items
    former = (await library.playlists(past=True, cursor=None, limit=5)).items

    assert [item.name for item in current] == ["Kept", "Theirs"]
    assert [item.name for item in former] == ["Gone"]


async def test_suggestions_are_reviewed_and_decisions_listed(
    session: AsyncSession, session_factory: Factory, build: Build
) -> None:
    await seed_three_sources(session)
    await build()

    def uows() -> SqlAlchemyCatalogUnitOfWork:
        return SqlAlchemyCatalogUnitOfWork(session_factory)

    session.add_all(
        CatalogArtistLinkRow(
            source="discogs",
            source_key=str(number),
            artist_id=1,
            method="name",
            confidence=confidence,
            status="pending",
            matched_source="discogs",
            matched_key="77",
        )
        for number, confidence in ((78, 0.6), (201, 0.9), (202, 0.6))
    )
    await session.commit()
    review = ReviewMatchesUseCase(uows, discogs=True)

    first = await review.execute(CatalogKind.artist, 2)
    rest = await review.execute(CatalogKind.artist, 2, first.next_cursor)

    assert first.total == 3
    assert [item.pair.confidence for item in [*first.items, *rest.items]] == [0.9, 0.6, 0.6]
    assert rest.next_cursor is None
    sides = [side for item in [*first.items, *rest.items] for side in (item.first, item.second)]
    assert any(side.info and side.info.fetched_at for side in sides)

    decide = DecideMatchUseCase(uows)
    await decide.decide(CatalogKind.artist, "discogs:77", "discogs:78", Decision.reject)
    await decide.decide(CatalogKind.release, "discogs:1", "discogs:2", Decision.confirm)
    decisions = ListDecisionsUseCase(uows)
    page = await decisions.execute(None, 1)
    second = await decisions.execute(None, 1, page.next_cursor)

    assert [page.items[0].kind, second.items[0].kind] == [CatalogKind.release, CatalogKind.artist]
    assert not page.items[0].applied
    assert second.next_cursor is None
    await build()
    assert (await decisions.execute(None, 5)).items[0].applied


async def test_reading_needs_no_more_than_the_rights_of_the_application(
    session: AsyncSession, build: Build, app_dsn: str
) -> None:
    ids = await seed_library(session)
    await seed_three_sources(session)
    await build()
    await session.execute(update(DiscogsReleaseRow).values(fetched_at=WHEN))
    await session.commit()
    engine = create_async_engine(app_dsn)
    factory = create_session_factory(engine)
    try:
        catalog, library = catalog_of(factory), library_of(factory)
        found = await catalog.search("burial", limit=5)
        assert found.artists[0].id is not None
        await catalog.entry(CatalogKind.artist, found.artists[0].id)
        await catalog.releases(ANYTHING, ReleaseSort.year, cursor=None, limit=5)
        await catalog.release(found.releases[0].id) if found.releases else None
        await catalog.statistics()
        await library.summary()
        await library.playlist_tracks(ids["playlist"], cursor=None, limit=5)

        def uows() -> SqlAlchemyCatalogUnitOfWork:
            return SqlAlchemyCatalogUnitOfWork(factory)

        await ReviewMatchesUseCase(uows, discogs=True).execute(None, 5)
        await DecideMatchUseCase(uows).decide(
            CatalogKind.artist, "discogs:77", "discogs:78", Decision.reject
        )
        await ListDecisionsUseCase(uows).execute(None, 5)
    finally:
        await engine.dispose()


async def test_each_side_of_a_suggestion_is_described(
    session: AsyncSession, session_factory: Factory, build: Build
) -> None:
    await seed_three_sources(session)
    await build()
    await session.execute(update(DiscogsReleaseRow).values(fetched_at=WHEN))
    await session.commit()
    catalog = catalog_of(session_factory)

    artist = await catalog.side(CatalogKind.artist, "discogs:77")
    label = await catalog.side(CatalogKind.label, "bandcamp:account:50")
    group = await catalog.side(CatalogKind.group, "spotify:untrue")
    edition = await catalog.side(CatalogKind.release, "discogs:2")

    assert (artist.name, artist.releases, artist.discogs_fetched_at) == ("Burial", 2, WHEN)
    assert [release.title for release in artist.sample] == ["Street Halo", "Untrue"]
    assert artist.labels == ("Hyperdub",)
    assert artist.countries == ("UK",)
    assert label.artists[0] == "Burial"
    assert (group.editions, group.year, group.artists) == (2, 2006, ("Burial",))
    assert "Hyperdub HDBCD002" in group.labels
    assert group.barcodes
    assert (edition.editions, edition.formats) == (1, ("2xVinyl, LP, Album",))
    assert edition.labels == ("Hyperdub HDBLP002",)
    with pytest.raises(EntryNotFoundError):
        await catalog.side(CatalogKind.artist, "discogs:79")
