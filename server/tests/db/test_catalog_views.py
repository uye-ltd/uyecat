"""The discography views: what one row is, and that no join multiplies rows."""

from collections.abc import Awaitable, Callable
from datetime import date
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.db.test_catalog_build import (
    UPC,
    discogs_release,
    seed_three_sources,
    spotify_album,
)
from uyecat.domain.bandcamp import (
    BandcampAccount,
    BandcampItemType,
    BandcampRelease,
    BandcampTrack,
)
from uyecat.domain.discogs import (
    DiscogsMaster,
    ReleaseArtist,
    ReleaseFormat,
    ReleaseLabel,
)
from uyecat.domain.models import (
    AlbumType,
)
from uyemanager.app.build_catalog import (
    BuildCatalogUseCase,
)
from uyemanager.app.decide import (
    DecideMatchUseCase,
    ReviewMatchesUseCase,
)
from uyemanager.domain.catalog import (
    CatalogKind,
    Decision,
)
from uyemanager.infra.db.bandcamp.repository import (
    SqlAlchemyBandcampRepository,
)
from uyemanager.infra.db.catalog.uow import (
    SqlAlchemyCatalogUnitOfWork,
)
from uyemanager.infra.db.discogs.repository import (
    SqlAlchemyDiscogsRepository,
)

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

Factory = async_sessionmaker[AsyncSession]
Build = Callable[[], Awaitable[None]]
Row = dict[str, Any]

ANN = ReleaseArtist(name="Ann", artist_id=1)
BOB = ReleaseArtist(name="Bob (4)", artist_id=2)
CD = ReleaseFormat(name="CD", qty=1, descriptions=("Album",))
LP = ReleaseFormat(name="Vinyl", qty=2, descriptions=("LP", "Album"))


@pytest.fixture
def uow(session_factory: Factory) -> Callable[[], SqlAlchemyCatalogUnitOfWork]:
    return lambda: SqlAlchemyCatalogUnitOfWork(session_factory)


@pytest.fixture
def build(session: AsyncSession, uow: Callable[[], SqlAlchemyCatalogUnitOfWork]) -> Build:
    async def run() -> None:
        await session.commit()
        await BuildCatalogUseCase(uow).execute()

    return run


async def rows(session: AsyncSession, view: str, order: str) -> list[Row]:
    result = await session.execute(text(f"SELECT * FROM catalog.{view} ORDER BY {order}"))  # noqa: S608
    found = [dict(row) for row in result.mappings()]
    await session.commit()  # an open read would block the next build
    return found


async def artist_rows(session: AsyncSession) -> list[Row]:
    return await rows(session, "artist_discography", "artist_name, artist_id, year, title")


async def label_rows(session: AsyncSession) -> list[Row]:
    return await rows(session, "label_discography", "label_name, label_id, catno, release_id")


async def seed_one_busy_group(session: AsyncSession) -> None:
    """Two artists, two editions, two labels, one of them with two catalogue numbers."""
    await SqlAlchemyDiscogsRepository(session).upsert_masters(
        [DiscogsMaster(id=5, title="Split Skies", year=1999)]
    )
    north = ReleaseLabel(name="North", label_id=10, catno="N1")
    await discogs_release(
        session,
        1,
        "Split Skies",
        BOB,
        ANN,
        ReleaseArtist(name="Guest", artist_id=3, role="Featuring", is_extra=True),
        master_id=5,
        year=1999,
        country="UK",
        formats=(CD, LP),
        labels=(
            north,
            ReleaseLabel(name="North", label_id=10, catno="N1X"),
            north,
            ReleaseLabel(name="South", label_id=11, catno="none"),
        ),
    )
    await discogs_release(
        session, 2, "Split Skies", BOB, ANN, master_id=5, year=2009, labels=(north,)
    )


async def test_lists_do_not_multiply_rows(session: AsyncSession, build: Build) -> None:
    await seed_one_busy_group(session)
    await build()

    artists = await artist_rows(session)
    assert [(r["artist_name"], r["role"]) for r in artists] == [
        ("Ann", "main"),
        ("Bob", "main"),
        ("Guest", "appearance"),
    ]
    for row in artists:
        assert (row["title"], row["type"], row["year"]) == ("Split Skies", "album", 1999)
        assert row["editions"] == 2
        assert row["labels"] == ["North", "South"]
        assert row["source_ids"] == {"discogs": ["master:5"]}

    labels = await label_rows(session)
    assert [(r["label_name"], r["catno"], r["year"]) for r in labels] == [
        ("North", "N1", 1999),
        ("North", "N1", 2009),
        ("North", "N1X", 1999),
        ("South", None, 1999),
    ]
    for row in labels:
        # As credited, without the guest.
        assert row["artists"] == ["Bob", "Ann"]
        assert (row["title"], row["sources"]) == ("Split Skies", ["discogs"])
    assert (labels[0]["format"], labels[0]["country"]) == ("CD, Album + 2xVinyl, LP, Album", "UK")
    assert labels[1]["country"] is None


async def test_a_compilation_lists_its_artists_as_appearances(
    session: AsyncSession, build: Build
) -> None:
    await discogs_release(
        session,
        1,
        "Night Tracks",
        ReleaseArtist(name="Various", artist_id=194),
        ReleaseArtist(name="Ann", artist_id=1, role="Featuring", is_extra=True),
        formats=(ReleaseFormat(name="CD", qty=1, descriptions=("Compilation",)),),
        labels=(ReleaseLabel(name="North", label_id=10, catno="N2"),),
    )
    await build()

    (artist,) = await artist_rows(session)
    assert (artist["artist_name"], artist["role"], artist["type"]) == (
        "Ann",
        "appearance",
        "compilation",
    )
    (label,) = await label_rows(session)
    assert label["artists"] == ["Various"]


async def test_releases_without_labels_or_artists_are_handled(
    session: AsyncSession, build: Build
) -> None:
    await spotify_album(session, "solo", "Frozen Lake", "x=Aurora")
    await discogs_release(
        session, 1, "Anonymous Work", labels=(ReleaseLabel(name="North", label_id=10),), formats=()
    )
    await build()

    (artist,) = await artist_rows(session)
    assert (artist["labels"], artist["editions"]) == ([], 1)
    (label,) = await label_rows(session)
    assert (label["artists"], label["catno"], label["format"]) == ([], None, None)


async def test_a_pending_link_is_not_an_id(session: AsyncSession, build: Build) -> None:
    """Same artist and title, but Discogs says EP and Spotify album: only a suggestion."""
    for number, title in enumerate(("Frozen Lake", "Burning Sky"), start=1):
        await spotify_album(session, f"s{number}", title, "x=Aurora")
        await discogs_release(session, number, title, ReleaseArtist(name="Aurora", artist_id=5))
    await spotify_album(session, "s3", "Hollow Ground", "x=Aurora")
    await discogs_release(
        session,
        3,
        "Hollow Ground",
        ReleaseArtist(name="Aurora", artist_id=5),
        formats=(ReleaseFormat(name="CD", qty=1, descriptions=("EP",)),),
    )
    await build()

    pending = await session.scalar(
        text("SELECT count(*) FROM catalog.group_links WHERE status = 'pending'")
    )
    assert pending == 1
    found = await artist_rows(session)
    assert len(found) == 4
    hollow = [r["source_ids"] for r in found if r["title"] == "Hollow Ground"]
    assert sorted(hollow, key=str) == [{"discogs": ["release:3"]}, {"spotify": ["s3"]}]


@pytest.mark.parametrize(
    ("view", "column"),
    [("artist_discography", "artist_id"), ("label_discography", "label_id")],
)
async def test_one_entity_is_read_by_index(
    session: AsyncSession, build: Build, view: str, column: str
) -> None:
    await seed_one_busy_group(session)
    await build()
    await session.execute(text("SET LOCAL enable_seqscan = off"))

    plan = "\n".join(
        (
            await session.scalars(
                text(f"EXPLAIN SELECT * FROM catalog.{view} WHERE {column} = 1")  # noqa: S608
            )
        ).all()
    )

    assert "Index" in plan
    assert "Seq Scan" not in plan


async def test_the_grain_is_documented_in_the_database(session: AsyncSession) -> None:
    for view in ("artist_discography", "label_discography"):
        comment = await session.scalar(
            text("SELECT obj_description(CAST(:view AS regclass))"), {"view": f"catalog.{view}"}
        )
        assert comment is not None
        assert comment.startswith("One row per (")


async def test_three_sources_from_collection_to_decisions(
    session: AsyncSession, build: Build, uow: Callable[[], SqlAlchemyCatalogUnitOfWork]
) -> None:
    await seed_three_sources(session)
    # Known by name only, until the user says who it is.
    await spotify_album(session, "lone", "Night Bus", "opt=Optimum", album_type=AlbumType.single)
    await SqlAlchemyBandcampRepository(session).upsert_accounts(
        [BandcampAccount(id=60, name="Optimum")]
    )
    await SqlAlchemyBandcampRepository(session).upsert_release(
        BandcampRelease(
            BandcampItemType.album,
            600,
            60,
            title="Elsewhere",
            release_date=date(2015, 1, 1),
            tracks=(BandcampTrack(title="One"),),
        )
    )
    await build()

    artists = await artist_rows(session)
    burial = [r for r in artists if r["artist_name"] == "Burial"]
    assert [(r["title"], r["year"], r["editions"], r["role"]) for r in burial] == [
        ("Untrue", 2006, 2, "main"),
        ("Street Halo", 2011, 2, "main"),
    ]
    assert burial[0]["source_ids"] == {
        "spotify": ["untrue"],
        "discogs": ["master:5"],
        "bandcamp": ["album:500"],
    }
    labels = await label_rows(session)
    assert [(r["label_name"], r["catno"], r["title"], r["sources"]) for r in labels] == [
        ("Hyperdub", "HDBCD002", "Untrue", ["bandcamp", "discogs", "spotify"]),
        ("Hyperdub", "HDBLP002", "Untrue", ["discogs"]),
        ("Hyperdub", None, "Rare Dub", ["bandcamp"]),
    ]
    optimum = {r["artist_id"] for r in artists if r["artist_name"].casefold() == "optimum"}
    assert len(optimum) > 1

    # Confirm what the review shows, with the keys as it prints them.
    review = ReviewMatchesUseCase(uow)
    decide = DecideMatchUseCase(uow)
    report = await review.execute(CatalogKind.artist, 50)
    pair = next(
        i for i in report.items if {i.first.key.key, i.second.key.key} == {"opt", "60:optimum"}
    )
    first, second = (str(side.as_dict()["key"]) for side in (pair.first, pair.second))
    await decide.decide(CatalogKind.artist, first, second, Decision.confirm)
    assert pair not in (await review.execute(CatalogKind.artist, 50)).items
    await build()

    def titles_of(found: list[Row], title: str) -> set[str]:
        wanted = {r["artist_id"] for r in found if r["title"] == title}
        return {r["title"] for r in found if r["artist_id"] in wanted}

    confirmed = await artist_rows(session)
    assert {"Night Bus", "Elsewhere"} <= titles_of(confirmed, "Night Bus")

    # Change of mind.
    await decide.decide(CatalogKind.artist, second, first, Decision.reject)
    await build()

    rejected = await artist_rows(session)
    assert "Elsewhere" not in titles_of(rejected, "Night Bus")
    assert len(await label_rows(session)) == 3
    assert pair not in (await review.execute(CatalogKind.artist, 50)).items


async def test_a_release_reject_moves_its_sources_to_another_row(
    session: AsyncSession, build: Build, uow: Callable[[], SqlAlchemyCatalogUnitOfWork]
) -> None:
    await spotify_album(session, "untrue", "Untrue", "b=Burial", upc=UPC, label="Hyperdub")
    await discogs_release(
        session,
        1,
        "Untrue",
        ReleaseArtist(name="Burial", artist_id=77),
        barcode=UPC,
        labels=(ReleaseLabel(name="Hyperdub", label_id=9, catno="HDBCD002"),),
    )
    await build()
    (row,) = await label_rows(session)
    assert row["sources"] == ["discogs", "spotify"]

    await DecideMatchUseCase(uow).decide(
        CatalogKind.release, "spotify:untrue", "discogs:1", Decision.reject
    )
    await build()

    assert [(r["catno"], r["sources"]) for r in await label_rows(session)] == [
        ("HDBCD002", ["discogs"]),
        (None, ["spotify"]),
    ]
    (artist,) = await artist_rows(session)
    assert artist["editions"] == 2
