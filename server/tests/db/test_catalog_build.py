"""`catalog build` against a real database, with every source filled through its repository."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import date
from typing import Any

import httpx
import pytest
from sqlalchemy import Table, func, insert, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from typer.testing import CliRunner

from tests.conftest import (
    make_settings,
)
from uyecat.app.stop import (
    StopController,
    StopReason,
)
from uyecat.domain.bandcamp import (
    BandcampAccount,
    BandcampItemType,
    BandcampRelease,
    BandcampTrack,
    ListedRelease,
)
from uyecat.domain.discogs import (
    DiscogsArtist,
    DiscogsLabel,
    DiscogsMaster,
    DiscogsRelease,
    DiscogsTarget,
    ReleaseArtist,
    ReleaseFormat,
    ReleaseIdentifier,
    ReleaseLabel,
)
from uyecat.domain.discogs import (
    ListedRelease as DiscogsListed,
)
from uyecat.domain.errors import (
    CatalogBuildError,
    CatalogBusyError,
)
from uyecat.domain.models import (
    AlbumGroup,
    AlbumType,
    ArtistCredit,
    ExternalIds,
    Image,
)
from uyecat_tests.factories import (
    make_album,
    make_artist,
    make_link,
    make_track,
    sid,
)
from uyemanager.app.build_catalog import (
    BuildCatalogUseCase,
)
from uyemanager.cli.app import (
    app,
)
from uyemanager.core.settings import (
    DbSettings,
    Settings,
)
from uyemanager.domain.catalog import (
    CatalogContent,
    CatalogKind,
    CatalogSource,
    Decision,
    MatchDecision,
    SourceKey,
)
from uyemanager.infra.db.bandcamp.repository import (
    SqlAlchemyBandcampRepository,
)
from uyemanager.infra.db.catalog.models import (
    CATALOG_SCHEMA,
    CatalogArtistLinkRow,
    CatalogArtistRow,
    CatalogGroupArtistRow,
    CatalogGroupLinkRow,
    CatalogGroupRow,
    CatalogLabelLinkRow,
    CatalogLabelRow,
    CatalogMatchDecisionRow,
    CatalogReleaseLabelRow,
    CatalogReleaseLinkRow,
    CatalogReleaseRow,
)
from uyemanager.infra.db.catalog.repository import (
    SqlAlchemyCatalogStore,
)
from uyemanager.infra.db.catalog.uow import (
    SqlAlchemyCatalogUnitOfWork,
)
from uyemanager.infra.db.discogs.repository import (
    SqlAlchemyDiscogsRepository,
)
from uyemanager.infra.db.models import (
    OPS_SCHEMA,
    Base,
)
from uyemanager.infra.db.repository_set import (
    SqlAlchemyRepositories,
)

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

Factory = async_sessionmaker[AsyncSession]
Build = Callable[[], Awaitable[dict[str, int]]]

S, D, B = CatalogSource.spotify, CatalogSource.discogs, CatalogSource.bandcamp
UPC = "5060003470021"
SOURCES = [t for t in Base.metadata.sorted_tables if t.schema not in (CATALOG_SCHEMA, OPS_SCHEMA)]
# Without what the builds keep about themselves.
CATALOG = [
    t
    for t in Base.metadata.sorted_tables
    if t.schema == CATALOG_SCHEMA and t.name not in {"changes", "build_state"}
]


@pytest.fixture
def build(session: AsyncSession, session_factory: Factory) -> Build:
    async def run() -> dict[str, int]:
        await session.commit()  # or the test would go on reading what was there before
        use_case = BuildCatalogUseCase(lambda: SqlAlchemyCatalogUnitOfWork(session_factory))
        return (await use_case.execute(force=True)).counters

    return run


async def spotify_album(
    session: AsyncSession,
    key: str,
    title: str,
    *artists: str,
    year: int = 2007,
    upc: str | None = None,
    **fields: Any,  # noqa: ANN401
) -> None:
    """Store an album; an artist is written ``key=name``."""
    credited = tuple(
        ArtistCredit(source_id=sid(a.partition("=")[0]), name=a.partition("=")[2]) for a in artists
    )
    catalog = SqlAlchemyRepositories(session).catalog
    await catalog.upsert_artist_credits(credited)
    await catalog.upsert_albums(
        [
            make_album(
                source_id=sid(key),
                name=title,
                artists=credited,
                release_date_raw=f"{year}-11-05",
                release_date=date(year, 11, 5),
                external_ids=ExternalIds(upc=upc),
                **({"label": None} | fields),
            )
        ]
    )


async def discogs_release(
    session: AsyncSession,
    key: int,
    title: str,
    *artists: ReleaseArtist,
    barcode: str = "",
    **fields: Any,  # noqa: ANN401
) -> None:
    defaults: dict[str, Any] = {
        "year": 2007,
        "formats": (ReleaseFormat(name="CD", qty=1, descriptions=("Album",)),),
    }
    await SqlAlchemyDiscogsRepository(session).upsert_release(
        DiscogsRelease(
            id=key,
            title=title,
            artists=artists,
            identifiers=(ReleaseIdentifier(type="Barcode", value=barcode),) if barcode else (),
            **(defaults | fields),
        )
    )


async def seed_three_sources(session: AsyncSession) -> None:
    """One album known to everyone, one to Spotify and Discogs, one to Bandcamp alone."""
    burial = ReleaseArtist(name="Burial (2)", artist_id=77)
    await spotify_album(
        session,
        "untrue",
        "Untrue",
        "bur=Burial",
        upc=UPC,
        label="Hyperdub Records",
        images=(Image(url="https://img/untrue", width=640, height=640),),
    )
    await spotify_album(
        session, "halo", "Street Halo", "bur=Burial", year=2011, album_type=AlbumType.single
    )
    discogs = SqlAlchemyDiscogsRepository(session)
    await discogs.upsert_masters([DiscogsMaster(id=5, title="Untrue", year=2006)])
    await discogs_release(
        session,
        1,
        "Untrue",
        burial,
        ReleaseArtist(name="Guest", artist_id=78, role="Featuring", is_extra=True),
        ReleaseArtist(name="Engineer", artist_id=79, role="Mastered By", is_extra=True),
        barcode="5 060003 470021",
        master_id=5,
        country="UK",
        released="2007-11-05",
        labels=(ReleaseLabel(name="Hyperdub", label_id=9, catno="HDBCD002"),),
    )
    await discogs_release(
        session,
        2,
        "Untrue",
        burial,
        master_id=5,
        year=2007,
        formats=(ReleaseFormat(name="Vinyl", qty=2, descriptions=("LP", "Album")),),
        labels=(ReleaseLabel(name="Hyperdub", label_id=9, catno="HDBLP002"),),
    )
    await discogs_release(
        session,
        3,
        "Street Halo",
        burial,
        year=2011,
        formats=(ReleaseFormat(name="Vinyl", qty=1, descriptions=('12"', "EP")),),
        labels=(ReleaseLabel(name="Not On Label", label_id=10),),
    )
    bandcamp = SqlAlchemyBandcampRepository(session)
    await bandcamp.upsert_accounts([BandcampAccount(id=50, name="Hyperdub", is_label=True)])
    await bandcamp.upsert_release(
        BandcampRelease(
            BandcampItemType.album,
            500,
            50,
            title="Untrue",
            artist="Burial",
            upc=UPC,
            release_date=date(2007, 11, 5),
            url="https://h.example.com/untrue",
            tags=("dubstep",),
            tracks=tuple(BandcampTrack(title=f"T{i}", artist="Burial") for i in range(13)),
        )
    )
    await bandcamp.upsert_release(
        BandcampRelease(
            BandcampItemType.track,
            500,
            50,
            title="Rare Dub",
            artist="Ikonika",
            release_date=date(2012, 1, 1),
            url="https://h.example.com/rare",
            art_id=3,
            tracks=(
                BandcampTrack(title="Rare Dub", artist="Ikonika feat. Burial"),
                BandcampTrack(title="Rare Dub 2", artist="Optimum"),
            ),
        )
    )
    await session.commit()


async def dump(session_factory: Factory, tables: list[Table]) -> dict[str, list[tuple[Any, ...]]]:
    async with session_factory() as session:
        return {
            table.fullname: [
                tuple(row)
                for row in await session.execute(
                    select(
                        *(
                            c
                            for c in table.c
                            if not (table.name.endswith("_links") and c.name == "id")
                        )
                    ).order_by(*table.primary_key.columns)
                )
            ]
            for table in tables
        }


async def ids(session: AsyncSession, model: Any) -> dict[tuple[str, str], int]:  # noqa: ANN401
    column = next(c for c in model.__table__.c if c.name.endswith("_id"))
    rows = await session.execute(
        select(model.source, model.source_key, column).where(model.status != "pending")
    )
    return {(source, key): entity for source, key, entity in rows}


async def decide(
    session: AsyncSession, kind: CatalogKind, a: SourceKey, b: SourceKey, decision: Decision
) -> None:
    made = MatchDecision.of(kind, a, b, decision)
    await session.execute(
        insert(CatalogMatchDecisionRow).values(
            entity_type=made.kind,
            left_source=made.left.source,
            left_key=made.left.key,
            right_source=made.right.source,
            right_key=made.right.key,
            decision=made.decision,
        )
    )
    await session.commit()


async def test_one_album_across_three_sources(session: AsyncSession, build: Build) -> None:
    await seed_three_sources(session)

    counters = await build()

    artists = await ids(session, CatalogArtistLinkRow)
    assert artists["spotify", "bur"] == artists["discogs", "77"] == artists["bandcamp", "50:burial"]
    assert ("discogs", "79") not in artists  # an engineer is not a catalog artist
    groups = await ids(session, CatalogGroupLinkRow)
    untrue = groups["spotify", "untrue"]
    assert untrue == groups["discogs", "master:5"] == groups["bandcamp", "album:500"]
    assert groups["spotify", "halo"] == groups["discogs", "release:3"]
    labels = await ids(session, CatalogLabelLinkRow)
    assert (
        labels["spotify", "hyperdub"] == labels["discogs", "9"] == labels["bandcamp", "account:50"]
    )
    assert ("discogs", "10") not in labels
    releases = await ids(session, CatalogReleaseLinkRow)
    edition = releases["discogs", "1"]
    assert edition == releases["spotify", "untrue"] == releases["bandcamp", "album:500"]
    assert releases["discogs", "2"] != edition

    group = await session.get_one(CatalogGroupRow, untrue)
    assert (group.title, group.type, group.year) == ("Untrue", "album", 2006)
    assert (await session.get_one(CatalogArtistRow, artists["discogs", "77"])).name == "Burial"
    assert (await session.get_one(CatalogLabelRow, labels["discogs", "9"])).name == "Hyperdub"
    row = await session.get_one(CatalogReleaseRow, edition)
    assert (row.country, row.formats, row.released) == ("UK", ["CD, Album"], "2007-11-05")
    assert (row.popularity, row.cover_url) == (71, "https://img/untrue")
    assert (row.buy_url, row.tags) == ("https://h.example.com/untrue", ["dubstep"])
    assert row.barcode == UPC
    vinyl = await session.get_one(CatalogReleaseRow, releases["discogs", "2"])
    assert (vinyl.formats, vinyl.cover_url, vinyl.tags) == (["2xVinyl, LP, Album"], None, [])
    catnos = await session.execute(
        select(CatalogReleaseLabelRow.catno, CatalogReleaseLabelRow.source).where(
            CatalogReleaseLabelRow.release_id == edition
        )
    )
    assert [tuple(r) for r in catnos] == [("HDBCD002", "discogs")]

    async def credits_of(group_id: int) -> list[tuple[int, str, str]]:
        credit = CatalogGroupArtistRow
        rows = await session.execute(
            select(credit.position, credit.name, credit.role)
            .where(credit.group_id == group_id)
            .order_by(credit.position)
        )
        return [(position, name, role) for position, name, role in rows]

    assert await credits_of(untrue) == [(0, "Burial", "main"), (1, "Guest", "appearance")]
    # Bandcamp alone: its own data is the fallback for every field.
    rare = await session.get_one(CatalogReleaseRow, releases["bandcamp", "track:500"])
    assert (rare.title, rare.year, rare.released) == ("Rare Dub", 2012, "2012-01-01")
    assert await credits_of(rare.group_id) == [(0, "Ikonika", "main"), (1, "Optimum", "appearance")]

    assert counters["releases_linked_by_barcode"] == 2
    assert counters["groups_linked_by_artist_title_year"] == 1
    assert (counters["groups"], counters["releases"], counters["appearances"]) == (3, 5, 2)


async def test_a_second_build_changes_nothing(
    session: AsyncSession, session_factory: Factory, build: Build
) -> None:
    await seed_three_sources(session)
    sources = await dump(session_factory, SOURCES)
    counters = await build()
    catalog = await dump(session_factory, CATALOG)

    assert await build() == counters

    assert await dump(session_factory, CATALOG) == catalog
    assert await dump(session_factory, SOURCES) == sources
    assert sum(len(rows) for rows in catalog.values()) > 20


async def test_ids_survive_growth_and_retired_ids_are_not_reused(
    session: AsyncSession, build: Build
) -> None:
    await spotify_album(session, "a", "Frozen Lake", "x=Aurora")
    await discogs_release(session, 1, "Frozen Lake", ReleaseArtist(name="Aurora", artist_id=5))
    await session.commit()
    await build()
    before = await ids(session, CatalogArtistLinkRow)
    assert before["spotify", "x"] != before["discogs", "5"]

    await spotify_album(session, "b", "Burning Sky", "x=Aurora")
    await discogs_release(session, 2, "Burning Sky", ReleaseArtist(name="Aurora", artist_id=5))
    await spotify_album(session, "c", "Unrelated", "y=Newcomer")
    await session.commit()
    await build()

    after = await ids(session, CatalogArtistLinkRow)
    kept = min(before.values())
    assert after["spotify", "x"] == after["discogs", "5"] == kept
    assert after["spotify", "y"] > max(before.values())


async def test_a_half_of_a_parallel_title_is_left_pending(
    session: AsyncSession, session_factory: Factory, build: Build
) -> None:
    aurora = ReleaseArtist(name="Aurora", artist_id=5)
    await spotify_album(session, "proof", "Frozen Lake", "x=Aurora", upc=UPC)
    await discogs_release(session, 1, "Frozen Lake", aurora, barcode=UPC)
    await spotify_album(session, "a", "Lullaby", "x=Aurora")
    await discogs_release(session, 2, "Колыбельная = Lullaby", aurora)
    await session.commit()

    counters = await build()
    catalog = await dump(session_factory, CATALOG)
    assert await build() == counters
    assert await dump(session_factory, CATALOG) == catalog

    groups = await ids(session, CatalogGroupLinkRow)
    assert groups["spotify", "a"] != groups["discogs", "release:2"]
    link = CatalogGroupLinkRow
    row = (await session.scalars(select(link).where(link.status == "pending"))).one()
    assert {(row.source, row.source_key), (row.matched_source, row.matched_key)} == {
        ("spotify", "a"),
        ("discogs", "release:2"),
    }
    assert row.method == "artist_title_year"


async def test_a_reject_splits_a_merge_and_survives_rebuilds(
    session: AsyncSession, build: Build
) -> None:
    await seed_three_sources(session)
    await build()
    merged = (await ids(session, CatalogReleaseLinkRow))["discogs", "1"]

    for other in (SourceKey(S, "untrue"), SourceKey(B, "album:500")):
        await decide(session, CatalogKind.release, SourceKey(D, "1"), other, Decision.reject)
    for _ in range(2):
        counters = await build()
        releases = await ids(session, CatalogReleaseLinkRow)
        assert releases["spotify", "untrue"] == releases["bandcamp", "album:500"] == merged
        assert releases["discogs", "1"] != merged
        assert counters["decisions"] == 2
        assert "releases_pending" not in counters
    count = await session.scalar(select(func.count()).select_from(CatalogMatchDecisionRow))
    assert count == 2


async def test_a_confirmation_turns_a_pending_link_into_a_confirmed_one(
    session: AsyncSession, build: Build
) -> None:
    await spotify_album(session, "a", "Frozen Lake", "x=Aurora")
    await discogs_release(session, 1, "Burning Sky", ReleaseArtist(name="Aurora (3)", artist_id=5))
    await session.commit()
    await build()
    link = CatalogArtistLinkRow
    pending = (await session.scalars(select(link).where(link.status == "pending"))).one()
    own = await ids(session, link)
    assert pending.artist_id == own["discogs", "5"] != own["spotify", "x"]
    assert (pending.method, pending.matched_source, pending.matched_key) == ("name", "discogs", "5")

    # A decision names exactly the pair of keys the pending row holds.
    assert pending.matched_source is not None
    assert pending.matched_key is not None
    await decide(
        session,
        CatalogKind.artist,
        SourceKey(CatalogSource(pending.source), pending.source_key),
        SourceKey(CatalogSource(pending.matched_source), pending.matched_key),
        Decision.confirm,
    )
    await build()

    session.expire_all()
    row = (await session.scalars(select(link).where(link.source == "spotify"))).one()
    assert (row.status, row.method) == ("confirmed", "decision")
    assert (await ids(session, link))["discogs", "5"] == row.artist_id


async def test_a_failed_build_leaves_the_previous_catalog(
    session: AsyncSession,
    session_factory: Factory,
    build: Build,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await seed_three_sources(session)
    await build()
    catalog = await dump(session_factory, CATALOG)
    await spotify_album(session, "new", "Newer Album", "z=Newcomer")
    await session.commit()
    write = SqlAlchemyCatalogStore.write

    async def fail_late(self: SqlAlchemyCatalogStore, content: CatalogContent) -> int:
        await write(self, content)
        raise RuntimeError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(SqlAlchemyCatalogStore, "write", fail_late)
        with pytest.raises(RuntimeError, match="disk full"):
            await build()
    assert await dump(session_factory, CATALOG) == catalog

    await build()
    assert await dump(session_factory, CATALOG) != catalog


async def test_an_interrupted_build_writes_nothing(
    session: AsyncSession, session_factory: Factory
) -> None:
    await seed_three_sources(session)
    stop = StopController()
    stop.request(StopReason.interrupted)
    use_case = BuildCatalogUseCase(lambda: SqlAlchemyCatalogUnitOfWork(session_factory), stop=stop)
    with pytest.raises(CatalogBuildError, match="unchanged"):
        await use_case.execute()
    assert not any((await dump(session_factory, CATALOG)).values())


async def test_only_one_build_runs_at_a_time(
    session_factory: Factory, build: Build, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with SqlAlchemyCatalogUnitOfWork(session_factory) as uow:
        await uow.catalog.lock()
        execute = AsyncSession.execute

        async def impatient(self: AsyncSession, statement: Any, *args: Any, **kw: Any) -> Any:  # noqa: ANN401
            if "'5s'" in str(statement):
                statement = text("SET LOCAL lock_timeout = '50ms'")
            return await execute(self, statement, *args, **kw)

        monkeypatch.setattr(AsyncSession, "execute", impatient)
        with pytest.raises(CatalogBusyError):
            await build()


async def test_what_has_no_name_or_was_never_fetched_stays_out(
    session: AsyncSession, build: Build
) -> None:
    spotify = SqlAlchemyRepositories(session)
    await spotify_album(session, "nameless", "", "x=Aurora", "blank=")
    await spotify_album(session, "named", "Frozen Lake", "x=Aurora", "blank=", "va=Various Artists")
    await spotify.catalog.upsert_artist_album_links(
        [make_link(artist_source_id=sid("x"), album_source_id=sid("minted"))]
    )
    discogs = SqlAlchemyDiscogsRepository(session)
    await discogs.upsert_artists([DiscogsArtist(id=5, name="Aurora")])
    await discogs.upsert_labels(
        [DiscogsLabel(id=6, name="Lab", parent_label_id=7, parent_label_name="Parent")]
    )
    await discogs.record_listing_page(
        DiscogsTarget.artist,
        5,
        [DiscogsListed(id=1, title="Listed Only", master_id=4)],
        page=1,
        total_pages=1,
    )
    bandcamp = SqlAlchemyBandcampRepository(session)
    await bandcamp.record_listing_page(
        50,
        [ListedRelease(BandcampItemType.album, 1, title="Listed Only")],
        page=1,
        total_pages=1,
        has_more=False,
    )
    await session.commit()

    await build()

    assert set(await ids(session, CatalogArtistLinkRow)) == {("spotify", "x"), ("discogs", "5")}
    assert set(await ids(session, CatalogLabelLinkRow)) == {("discogs", "6")}
    assert set(await ids(session, CatalogReleaseLinkRow)) == {("spotify", "named")}
    rows = await session.execute(
        select(CatalogGroupArtistRow.name, CatalogGroupArtistRow.artist_id.is_(None)).order_by(
            CatalogGroupArtistRow.position
        )
    )
    assert [tuple(r) for r in rows] == [("Aurora", False), ("Various Artists", True)]


async def test_a_gone_release_that_was_fetched_stays(session: AsyncSession, build: Build) -> None:
    await discogs_release(session, 1, "Frozen Lake", ReleaseArtist(name="Aurora", artist_id=5))
    await session.commit()
    await build()
    before = await ids(session, CatalogReleaseLinkRow)
    await session.execute(text("UPDATE discogs.releases SET gone_at = now()"))
    await session.commit()
    await build()
    assert await ids(session, CatalogReleaseLinkRow) == before


async def test_spotify_track_credits_and_appears_on_are_appearances(
    session: AsyncSession, build: Build
) -> None:
    repositories = SqlAlchemyRepositories(session)
    await spotify_album(session, "a", "Frozen Lake", "x=Aurora")
    for key, name in (("g", "Guest"), ("h", "Host")):
        await repositories.catalog.upsert_artists([make_artist(source_id=sid(key), name=name)])
    await repositories.catalog.upsert_tracks(
        [
            make_track(
                source_id=sid("t"),
                album_source_id=sid("a"),
                artists=(ArtistCredit(sid("x"), "Aurora"), ArtistCredit(sid("g"), "Guest")),
            )
        ]
    )
    await repositories.catalog.upsert_artist_album_links(
        [
            make_link(
                artist_source_id=sid("h"),
                album_source_id=sid("a"),
                album_group=AlbumGroup.appears_on,
            )
        ]
    )
    await session.commit()

    assert (await build())["appearances"] == 2

    credit = CatalogGroupArtistRow
    rows = await session.execute(select(credit.name, credit.role).order_by(credit.position))
    found = [tuple(r) for r in rows]
    assert found[0] == ("Aurora", "main")
    assert set(found[1:]) == {("Guest", "appearance"), ("Host", "appearance")}


async def test_a_guest_on_a_shared_track_appears_once_in_every_group_that_has_it(
    session: AsyncSession, build: Build
) -> None:
    # The first two are editions of one album.
    for key, title in (("a", "Frozen Lake"), ("a2", "Frozen Lake"), ("b", "Collected")):
        await spotify_album(session, key, title, "x=Aurora")
    credited = (ArtistCredit(sid("x"), "Aurora"), ArtistCredit(sid("g"), "Guest"))
    catalog = SqlAlchemyRepositories(session).catalog
    await catalog.upsert_artist_credits(credited)
    await catalog.upsert_tracks(
        [
            make_track(source_id=sid("t"), album_source_id=sid(key), artists=credited)
            for key in ("a", "a2", "b")
        ]
    )
    await session.commit()

    async def appearances() -> list[tuple[str, str]]:
        rows = await session.execute(
            select(CatalogGroupRow.title, CatalogGroupArtistRow.name)
            .join(CatalogGroupRow, CatalogGroupRow.id == CatalogGroupArtistRow.group_id)
            .where(CatalogGroupArtistRow.role == "appearance")
            .order_by(CatalogGroupRow.title)
        )
        return [(title, name) for title, name in rows]

    for _ in range(2):
        assert (await build())["appearances"] == 2
        assert await appearances() == [("Collected", "Guest"), ("Frozen Lake", "Guest")]
        await session.commit()


async def test_empty_sources_build_an_empty_catalog(build: Build) -> None:
    counters = await build()
    assert not any(counters.values())


async def test_a_decision_must_be_sorted(session: AsyncSession) -> None:
    values = {
        "entity_type": "artist",
        "left_source": "spotify",
        "left_key": "a",
        "right_source": "discogs",
        "right_key": "1",
        "decision": "reject",
    }
    with pytest.raises(IntegrityError, match="ordered"):
        await session.execute(insert(CatalogMatchDecisionRow).values(values))


def test_the_command_prints_counters_only_and_stays_offline(
    migrated_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def prepare() -> None:
        engine = create_async_engine(migrated_database)
        tables = ", ".join(t.fullname for t in reversed(Base.metadata.sorted_tables))
        async with engine.begin() as connection:
            await connection.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
        async with AsyncSession(engine, expire_on_commit=False) as session:
            await seed_three_sources(session)
        await engine.dispose()

    asyncio.run(prepare())
    settings = make_settings()
    patched = Settings(
        api=settings.api,
        db=DbSettings(_env_file=None, url=migrated_database),  # type: ignore[call-arg]
        scrape=settings.scrape,
        discogs=settings.discogs,
        bandcamp=settings.bandcamp,
    )
    monkeypatch.setattr("uyemanager.cli.runner.get_settings", lambda: patched)

    def refuse(*_: object, **__: object) -> None:
        raise AssertionError("catalog build tried to send an HTTP request")

    monkeypatch.setattr(httpx.AsyncClient, "send", refuse)
    runner = CliRunner()

    result = runner.invoke(app, ["catalog", "build"])
    assert result.exit_code == 0, result.output
    assert "groups_linked_by_barcode" in result.output
    for name in ("Burial", "Untrue", "Hyperdub", "HDBCD002"):
        assert name not in result.output

    result = runner.invoke(app, ["--output-format", "json", "catalog", "build", "--force"])
    assert result.exit_code == 0
    assert '"groups": 3' in result.output

    result = runner.invoke(app, ["catalog", "build"])
    assert result.exit_code == 0
    assert "Nothing has changed" in result.output
