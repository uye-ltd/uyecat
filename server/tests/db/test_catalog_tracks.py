"""How `catalog build` finds recordings in the stored tracks and keeps their rows and ids."""

from collections.abc import Awaitable, Callable, Mapping
from datetime import date
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.db.test_catalog_build import (
    UPC,
    seed_three_sources,
    spotify_album,
)
from uyecat.domain.bandcamp import (
    BandcampAccount,
    BandcampItemType,
    BandcampRelease,
    BandcampTrack,
)
from uyecat.domain.models import (
    AlbumType,
    ArtistCredit,
    ExternalIds,
    Image,
)
from uyecat_tests.factories import (
    make_artist,
    make_track,
    sid,
)
from uyemanager.app.build_catalog import (
    BuildCatalogUseCase,
)
from uyemanager.domain.catalog import (
    CatalogContent,
)
from uyemanager.infra.db.bandcamp.repository import (
    SqlAlchemyBandcampRepository,
)
from uyemanager.infra.db.catalog.repository import (
    SqlAlchemyCatalogStore,
)
from uyemanager.infra.db.catalog.uow import (
    SqlAlchemyCatalogUnitOfWork,
)
from uyemanager.infra.db.repository_set import (
    SqlAlchemyRepositories,
)

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

Factory = async_sessionmaker[AsyncSession]
Build = Callable[[], Awaitable[dict[str, int]]]
Row = dict[str, Any]

BURIAL = "bur=Burial"
CODE = "GBAYE0700001"
VIEWS = {
    "tracks": "track_id",
    "releases": "source, source_key",
    "release_tracks": "source, release_key, position",
    "track_keys": "source, source_key",
    "facets": "kind, key",
}


@pytest.fixture
def build(session: AsyncSession, session_factory: Factory) -> Build:
    async def run() -> dict[str, int]:
        await session.commit()
        use_case = BuildCatalogUseCase(lambda: SqlAlchemyCatalogUnitOfWork(session_factory))
        return (await use_case.execute(force=True)).counters

    return run


async def spotify_track(
    session: AsyncSession,
    key: str,
    album: str,
    title: str = "Archangel",
    *artists: str,
    isrc: str | None = None,
    **fields: Any,  # noqa: ANN401
) -> None:
    """Store a track of a stored album; an artist is written ``key=name``."""
    credited = tuple(
        ArtistCredit(sid(a.partition("=")[0]), a.partition("=")[2]) for a in artists or (BURIAL,)
    )
    catalog = SqlAlchemyRepositories(session).catalog
    await catalog.upsert_artist_credits(credited)
    await catalog.upsert_tracks(
        [
            make_track(
                source_id=sid(key),
                album_source_id=sid(album),
                name=title,
                artists=credited,
                external_ids=ExternalIds(isrc=isrc),
                **({"duration_ms": 238_000} | fields),
            )
        ]
    )


async def bandcamp_release(
    session: AsyncSession,
    *tracks: BandcampTrack,
    key: int = 500,
    is_label: bool = False,
    **fields: Any,  # noqa: ANN401
) -> None:
    repository = SqlAlchemyBandcampRepository(session)
    await repository.upsert_accounts([BandcampAccount(id=50, name="Burial", is_label=is_label)])
    defaults: dict[str, Any] = {"title": "Untrue", "artist": "Burial"}
    await repository.upsert_release(
        BandcampRelease(BandcampItemType.album, key, 50, tracks=tracks, **(defaults | fields))
    )


async def rows(session: AsyncSession, view: str) -> list[Row]:
    """Everything a view of ``published`` shows but the search column."""
    statement = f"SELECT * FROM published.{view} ORDER BY {VIEWS[view]}"  # noqa: S608
    found = [dict(row) for row in (await session.execute(text(statement))).mappings()]
    await session.commit()
    return [{name: value for name, value in row.items() if name != "search"} for row in found]


async def track_ids(session: AsyncSession) -> dict[str, int]:
    return {row["source_key"]: row["track_id"] for row in await rows(session, "track_keys")}


async def seed_four_releases(session: AsyncSession) -> None:
    """One recording on a single, an album, a compilation and on Bandcamp."""
    artists = SqlAlchemyRepositories(session).catalog
    await artists.upsert_artists(
        [make_artist(source_id=sid("bur"), name="Burial", genres=("UK Garage", "future garage"))]
    )
    await spotify_album(
        session, "single", "Archangel", BURIAL, year=2006, album_type=AlbumType.single
    )
    await spotify_album(
        session,
        "album",
        "Untrue",
        BURIAL,
        upc=UPC,  # which also tells that the two sources mean one artist
        label="Hyperdub Records",
        total_tracks=13,
        images=(
            Image(url="https://img/big", width=640, height=640),
            Image(url="https://img/small", width=64, height=64),
        ),
    )
    await spotify_album(
        session,
        "various",
        "Best of 2007",
        "va=Various Artists",
        year=2005,
        label="Rinse",
        album_type=AlbumType.compilation,
    )
    await spotify_track(session, "one", "single", isrc="GB-AYE-07-00001")
    # The same source track is on two releases.
    await spotify_track(session, "two", "album", isrc=CODE, duration_ms=239_000, track_number=2)
    await spotify_track(session, "two", "various", isrc=CODE, duration_ms=239_000, track_number=7)
    await spotify_track(session, "three", "various")
    await bandcamp_release(
        session,
        BandcampTrack("Archangel", id=900, number=2, duration_seconds=238),
        BandcampTrack("Unknown Interlude", artist="Burial feat. Guest"),
        release_date=date(2008, 1, 1),
        art_id=11137000,
        url="https://burial.example.com/untrue",
        tags=("Future Garage", "London"),
        label="hyperdub",
        upc=UPC,
    )


async def test_the_copies_of_a_recording_are_one_track(session: AsyncSession, build: Build) -> None:
    await seed_four_releases(session)

    counters = await build()

    ids = await track_ids(session)
    assert len({ids[key] for key in ("one", "two", "three", "track:900")}) == 1
    track, interlude = await rows(session, "tracks")
    assert track == {
        "track_id": ids["one"],
        "source": "spotify",
        "source_key": "one",
        "title": "Archangel",
        "artists": ["Burial"],
        "duration_ms": 238_000,
        "isrc": CODE,
        "explicit": False,
        "year": 2005,  # of the compilation, the earliest of all
        "release_source": "spotify",
        "release_key": "single",  # but its own release is not a compilation
        "release_title": "Archangel",
        "label": None,
        "cover_url": "https://i.scdn.co/image/ok",
        "tags": ["future garage", "london", "uk garage"],
        "label_keys": ["hyperdub", "rinse"],
    }
    # Bandcamp alone, without an id of its own.
    assert interlude["source_key"] == "album:500:1"
    assert (interlude["artists"], interlude["duration_ms"]) == (["Burial feat. Guest"], None)
    assert (interlude["explicit"], interlude["year"]) == (None, 2008)
    assert {k: v for k, v in counters.items() if "track" in k} == {
        "tracks": 2,
        "track_releases": 4,
        "track_sources": 5,
        "tracks_linked_by_isrc": 1,
        "tracks_linked_by_artist_title_duration": 2,
    }


async def test_a_release_is_described_by_its_own_source(
    session: AsyncSession, build: Build
) -> None:
    await seed_four_releases(session)
    await build()

    releases = {row["source_key"]: row for row in await rows(session, "releases")}
    album, bandcamp = releases["album"], releases["album:500"]
    assert album["group_id"] == bandcamp["group_id"] != releases["single"]["group_id"]
    assert {key: row["is_main"] for key, row in releases.items()} == {
        "single": True,
        "album": True,
        "various": True,
        "album:500": False,
    }
    assert (album["title"], album["artists"], album["type"]) == ("Untrue", ["Burial"], "album")
    assert (album["released"], album["year"]) == ("2007-11-05", 2007)
    assert (album["label"], album["label_key"]) == ("Hyperdub Records", "hyperdub")
    assert album["cover_url"] == "https://img/big"
    assert album["url"] == "https://open.spotify.com/artist/album"
    assert (album["track_count"], album["total_tracks"]) == (1, 13)
    assert (album["duration_ms"], album["tags"]) == (239_000, ["future garage", "uk garage"])
    assert releases["single"]["type"] == "single"
    assert (releases["various"]["artists"], releases["various"]["tags"]) == (
        ["Various Artists"],
        [],
    )

    assert (bandcamp["label"], bandcamp["label_key"]) == ("hyperdub", "hyperdub")
    assert bandcamp["cover_url"] == "https://f4.bcbits.com/img/a0011137000_5.jpg"
    assert bandcamp["url"] == "https://burial.example.com/untrue"
    assert (bandcamp["track_count"], bandcamp["total_tracks"]) == (2, 2)
    assert (bandcamp["duration_ms"], bandcamp["released"]) == (None, "2008-01-01")

    listed = await rows(session, "release_tracks")
    found = [(r["release_key"], r["position"], r["track_number"], r["track_key"]) for r in listed]
    assert found == [
        ("album:500", 1, 2, "track:900"),
        ("album:500", 2, 2, "album:500:1"),
        ("album", 1, 2, "two"),
        ("single", 1, 1, "one"),
        ("various", 1, 1, "three"),
        ("various", 2, 7, "two"),
    ]
    assert await rows(session, "facets") == [
        {"kind": "label", "key": "hyperdub", "name": "Hyperdub Records", "tracks": 2},
        {"kind": "label", "key": "rinse", "name": "Rinse", "tracks": 1},
        {"kind": "tag", "key": "future garage", "name": "Future Garage", "tracks": 2},
        {"kind": "tag", "key": "london", "name": "London", "tracks": 2},
        {"kind": "tag", "key": "uk garage", "name": "UK Garage", "tracks": 1},
    ]


async def test_the_complete_copy_of_an_album_is_the_main_one(
    session: AsyncSession, build: Build
) -> None:
    for key, year in (("early", 2006), ("full", 2007), ("second", 2007)):
        await spotify_album(session, key, "Untrue", BURIAL, year=year, total_tracks=1)
    await spotify_track(session, "a", "full")
    await spotify_track(session, "a", "second")
    await build()

    releases = {row["source_key"]: row for row in await rows(session, "releases")}
    assert len({row["group_id"] for row in releases.values()}) == 1
    assert [key for key, row in releases.items() if row["is_main"]] == ["full"]
    assert (releases["early"]["track_count"], releases["early"]["duration_ms"]) == (0, None)


async def test_a_release_named_after_its_artist_has_no_label(
    session: AsyncSession, build: Build
) -> None:
    await spotify_album(session, "own", "Untrue", BURIAL, label="Burial")
    await spotify_track(session, "a", "own")
    await build()
    assert [(r["label"], r["label_key"]) for r in await rows(session, "releases")] == [(None, None)]
    assert [r["label_keys"] for r in await rows(session, "tracks")] == [[]]


async def test_what_has_no_title_stays_out(session: AsyncSession, build: Build) -> None:
    await spotify_album(session, "nameless", "", BURIAL)
    await spotify_album(session, "named", "Untrue", BURIAL)
    await spotify_track(session, "homeless", "nameless", "Homeless")
    await spotify_track(session, "blank", "named", " ")
    await build()

    (track,) = await rows(session, "tracks")
    assert track["title"] == "Homeless"
    assert (track["release_source"], track["release_key"], track["year"]) == (None, None, None)
    assert await rows(session, "release_tracks") == []


async def physical(session: AsyncSession) -> Mapping[str, list[tuple[Any, ...]]]:
    """Where every row of the track tables is, who wrote it and whether it was locked since."""
    found = {}
    for table in ("tracks", "track_links", "track_releases", "track_release_items", "track_facets"):
        result = await session.execute(
            text(f"SELECT ctid::text, xmin::text, xmax::text, t::text FROM catalog.{table} t")  # noqa: S608
        )
        found[table] = sorted(tuple(row) for row in result)
    await session.commit()
    return found


async def test_a_second_build_writes_no_track(session: AsyncSession, build: Build) -> None:
    await seed_four_releases(session)
    counters = await build()
    before = await physical(session)
    assert all(before.values())

    assert await build() == counters

    assert await physical(session) == before


async def test_a_change_writes_only_the_rows_it_concerns(
    session: AsyncSession, build: Build
) -> None:
    await spotify_album(session, "album", "Untrue", BURIAL)
    await spotify_track(session, "a", "album", "Archangel")
    await spotify_track(session, "b", "album", "Raver", track_number=2)
    await build()
    before = await physical(session)

    await spotify_track(session, "b", "album", "Raver (Final)", track_number=2)
    await build()

    after = await physical(session)
    assert {name: len(set(after[name]) - set(before[name])) for name in after} == {
        "tracks": 1,
        "track_links": 0,
        "track_releases": 0,
        "track_release_items": 0,
        "track_facets": 0,
    }


async def test_what_the_sources_lost_disappears(session: AsyncSession, build: Build) -> None:
    await spotify_album(session, "album", "Untrue", BURIAL, label="Hyperdub")
    await spotify_track(session, "a", "album")
    await spotify_album(session, "other", "Street Halo", BURIAL, label="Rinse")
    await spotify_track(session, "b", "other", "Stolen Dog")
    await build()

    await session.execute(text("DELETE FROM spotify.albums WHERE name = 'Street Halo'"))
    await build()

    assert set(await track_ids(session)) == {"a"}
    assert [r["source_key"] for r in await rows(session, "releases")] == ["album"]
    assert [r["track_key"] for r in await rows(session, "release_tracks")] == ["a"]
    assert [r["key"] for r in await rows(session, "facets")] == ["hyperdub"]


async def test_ids_survive_growth_merge_and_split(session: AsyncSession, build: Build) -> None:
    await spotify_album(session, "album", "Untrue", BURIAL)
    await spotify_track(session, "a", "album")
    await spotify_track(session, "z", "album", duration_ms=100_000)
    await build()
    first = await track_ids(session)
    assert first["a"] != first["z"]

    # Growth: new copies join, also one that sorts before the old member.
    await spotify_track(session, "0", "album")
    await spotify_track(session, "b", "album")
    await build()
    assert await track_ids(session) == first | {"0": first["a"], "b": first["a"]}

    # Merge: the id with more members survives, also when it is not the lower one.
    await spotify_track(session, "z", "album")
    await build()
    assert set((await track_ids(session)).values()) == {first["a"]}

    # Split: the larger part keeps the id, and the retired id is not given out again.
    await spotify_track(session, "z", "album", duration_ms=100_000)
    await build()
    split = await track_ids(session)
    assert {split[key] for key in ("0", "a", "b")} == {first["a"]}
    assert split["z"] > max(first.values())


async def test_of_two_equal_parts_the_first_keeps_the_id(
    session: AsyncSession, build: Build
) -> None:
    await spotify_album(session, "album", "Untrue", BURIAL)
    for key in ("a", "b", "c", "d"):
        await spotify_track(session, key, "album")
    await build()
    before = (await track_ids(session))["a"]

    for key in ("a", "b"):
        await spotify_track(session, key, "album", duration_ms=100_000)
    await build()

    after = await track_ids(session)
    assert after["a"] == after["b"] == before
    assert after["c"] == after["d"] > before


async def test_namesakes_do_not_share_recordings(session: AsyncSession, build: Build) -> None:
    await spotify_album(session, "album", "Untrue", BURIAL)
    await spotify_track(session, "a", "album")
    await spotify_album(session, "stranger", "Nothing Alike", "other=Burial")
    await spotify_track(session, "b", "stranger", "Archangel", "other=Burial")
    await build()
    ids = await track_ids(session)
    assert ids["a"] != ids["b"]


async def test_results_are_copied_back_while_the_tracks_are_read(
    session: AsyncSession, build: Build, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cursor stays open between the pages, and an artist may span several of them."""
    for artist in ("a", "b", "c"):
        await spotify_album(session, artist, f"Album {artist}", f"{artist}=Artist {artist}")
        for number in range(3):
            await spotify_track(
                session, f"{artist}{number}", artist, "Archangel", f"{artist}=Artist {artist}"
            )
    expected = await build()
    ids = await track_ids(session)
    assert (expected["tracks"], expected["track_sources"]) == (3, 9)

    monkeypatch.setattr("uyemanager.app.catalog_tracks._BATCH", 1)
    monkeypatch.setattr("uyemanager.infra.db.catalog.tracks._PAGE", 2)

    assert await build() == expected
    assert await track_ids(session) == ids


async def test_readers_do_not_wait_for_a_build(
    session: AsyncSession,
    session_factory: Factory,
    build: Build,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The tracks are written, the rest of the catalog is locked, and the build is still open."""
    await spotify_album(session, "album", "Untrue", BURIAL, label="Hyperdub")
    await spotify_track(session, "a", "album")
    await build()
    before = {view: await rows(session, view) for view in VIEWS}
    await spotify_track(session, "a", "album", "Archangel (Final)")
    await spotify_track(session, "b", "album", "Raver")
    await session.commit()
    seen: dict[str, list[Row]] = {}
    write = SqlAlchemyCatalogStore.write

    async def read_during(self: SqlAlchemyCatalogStore, content: CatalogContent) -> int:
        appearances = await write(self, content)
        async with session_factory() as reader:
            for view in VIEWS:
                await reader.execute(text("SET lock_timeout = '1s'"))
                seen[view] = await rows(reader, view)
        return appearances

    monkeypatch.setattr(SqlAlchemyCatalogStore, "write", read_during)
    await build()

    assert seen == before
    assert [r["title"] for r in await rows(session, "tracks")] == ["Archangel (Final)", "Raver"]


@pytest.mark.parametrize(
    ("table", "values"),
    [
        ("tracks", "('discogs', '1', 'x', '', now())"),
        ("track_releases", "('discogs', '1', 1, 1, true, 'x', 'album', 0, '')"),
    ],
)
async def test_a_discogs_row_is_refused(session: AsyncSession, table: str, values: str) -> None:
    columns = {
        "tracks": "source, source_key, title, search, added_at",
        "track_releases": (
            "source, source_key, release_id, group_id, is_main, title, type, track_count, search"
        ),
    }[table]
    with pytest.raises(IntegrityError, match="_source"):
        await session.execute(text(f"INSERT INTO catalog.{table} ({columns}) VALUES {values}"))  # noqa: S608


async def test_a_build_with_every_source_fills_the_tracks(
    session: AsyncSession, build: Build
) -> None:
    await seed_three_sources(session)
    counters = await build()
    # Thirteen tracks of the Bandcamp album and the one that is a release of its own.
    assert (counters["tracks"], counters["track_releases"]) == (14, 4)
