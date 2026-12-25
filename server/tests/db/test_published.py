"""The contract of the ``published`` schema: what readers get, may do, and never see."""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from tests.db.test_catalog_build import (
    UPC,
    discogs_release,
    spotify_album,
)
from tests.db.test_catalog_tracks import (
    BURIAL,
    VIEWS,
    Build,
    bandcamp_release,
    build,  # noqa: F401  (a fixture)
    rows,
    spotify_track,
)
from tests.db.test_migrations import (
    run_alembic,
    scratch_dsn,  # noqa: F401  (a fixture)
)
from uyecat.domain.bandcamp import (
    BandcampTrack,
)
from uyecat.domain.discogs import (
    DiscogsMaster,
    ReleaseArtist,
    ReleaseFormat,
    ReleaseLabel,
)
from uyemanager.infra.db.discogs.repository import (
    SqlAlchemyDiscogsRepository,
)

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

COLUMNS = {
    "tracks": (
        "track_id source source_key title artists duration_ms isrc explicit year release_source"
        " release_key release_title label cover_url tags label_keys search"
    ),
    "releases": (
        "source source_key group_id is_main title artists type released year label label_key"
        " cover_url url track_count total_tracks duration_ms tags search"
    ),
    "release_tracks": "source release_key position disc_number track_number track_key track_id",
    "track_keys": "source source_key track_id",
    "facets": "kind key name tracks",
}


async def test_the_columns_are_those_promised(session: AsyncSession) -> None:
    found = await session.execute(
        text(
            "SELECT table_name, string_agg(column_name, ' ' ORDER BY ordinal_position)"
            " FROM information_schema.columns WHERE table_schema = 'published' GROUP BY table_name"
        )
    )
    assert dict(found.tuples().all()) == COLUMNS


async def test_the_views_read_the_track_tables_only(session: AsyncSession) -> None:
    found = await session.scalars(
        text(
            "SELECT DISTINCT table_schema || '.' || table_name"
            " FROM information_schema.view_table_usage WHERE view_schema = 'published'"
        )
    )
    assert set(found) == {
        "catalog.tracks",
        "catalog.track_links",
        "catalog.track_releases",
        "catalog.track_release_items",
        "catalog.track_facets",
    }


async def test_discogs_data_never_shows(session: AsyncSession, build: Build) -> None:
    """The Discogs release is the same edition, so the catalog itself is full of its words."""
    mark = "Zxdiscogs"
    burial = ReleaseArtist(name=f"Burial {mark}", artist_id=77, anv="Burial")
    await spotify_album(session, "album", "Untrue", BURIAL, upc=UPC, label="Hyperdub")
    await spotify_track(session, "a", "album")
    await bandcamp_release(session, BandcampTrack("Archangel", duration_seconds=238), upc=UPC)
    await SqlAlchemyDiscogsRepository(session).upsert_masters(
        [DiscogsMaster(id=5, title="Untrue", year=1901)]
    )
    await discogs_release(
        session,
        1,
        "Untrue",
        burial,
        ReleaseArtist(name=f"Guest {mark}", artist_id=78, role="Featuring", is_extra=True),
        barcode=UPC,
        master_id=5,
        year=1901,
        released="1901",
        country=mark,
        formats=(ReleaseFormat(name=mark, qty=1, descriptions=("Album",)),),
        labels=(ReleaseLabel(name=f"Hyperdub {mark}", label_id=9, catno=mark),),
    )
    await discogs_release(session, 2, f"Other {mark}", burial)
    await build()

    async def mentions(relation: str) -> int:
        count = await session.scalar(
            text(
                f"SELECT count(*) FROM {relation} r"  # noqa: S608
                f" WHERE r::text ILIKE '%{mark}%' OR r::text LIKE '%1901%'"
            )
        )
        return count or 0

    for relation in ("artists", "labels", "releases", "release_groups", "release_labels"):
        assert await mentions(f"catalog.{relation}"), relation
    for view in VIEWS:
        assert await rows(session, view)
        assert not await mentions(f"published.{view}"), view
    sources = await session.scalars(text("SELECT DISTINCT source FROM published.releases"))
    assert set(sources) == {"spotify", "bandcamp"}


@pytest.fixture
async def reader(session: AsyncSession) -> AsyncIterator[AsyncSession]:
    """Give a session the rights another project gets, and no more."""
    role = "published_test_reader"
    await session.execute(text(f"CREATE ROLE {role}"))
    await session.execute(text(f"GRANT USAGE ON SCHEMA published TO {role}"))
    await session.execute(text(f"GRANT SELECT ON ALL TABLES IN SCHEMA published TO {role}"))
    await session.execute(text(f"SET LOCAL ROLE {role}"))
    yield session
    await session.rollback()  # the role goes with it


async def test_a_reader_needs_the_published_schema_only(reader: AsyncSession) -> None:
    for view in VIEWS:
        await reader.execute(text(f"SELECT * FROM published.{view}"))  # noqa: S608
    found = await reader.execute(
        text("SELECT 1 FROM published.tracks WHERE search @@ published.search_query('burial')")
    )
    assert found.all() == []


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT 1 FROM catalog.tracks",
        "SELECT 1 FROM catalog.releases",
        "SELECT 1 FROM spotify.oauth_tokens",
        "SELECT 1 FROM discogs.releases",
        "DELETE FROM published.track_keys",
    ],
)
async def test_a_reader_gets_at_nothing_else(reader: AsyncSession, statement: str) -> None:
    with pytest.raises(ProgrammingError, match="permission denied"):
        await reader.execute(text(statement))


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("Björk Guðmundsdóttir", "bjork guðmundsdottir"),
        ("\uff21\uff22\uff22\uff21 \u2460", "abba 1"),
        ("ЁЛКИ Й", "елки и"),
        # Taken apart and put together again: "が" must not become "か" with a loose mark.
        ("ガール が", "ガール が"),
        ("Beyonce\u0301", "beyonce"),
        ("", ""),
        (None, None),
    ],
)
async def test_fold(session: AsyncSession, value: str | None, expected: str | None) -> None:
    assert await session.scalar(text("SELECT published.fold(:v)"), {"v": value}) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("Burial Unt", "'burial':* & 'unt':*"),
        ("AC/DC", "'ac':* & 'dc':*"),
        ("  Archangel!  ", "'archangel':*"),
        ("Don't", "'don':* & 't':*"),
        ("a & !b | (c) <-> d:*", "'a':* & 'b':* & 'c':* & 'd':*"),
        ("'; DROP TABLE x --\\", "'drop':* & 'table':* & 'x':*"),
        ("", ""),
        ("  \t\n", ""),
        ("?!... & | ' \\ :*", ""),
        (None, ""),
    ],
)
async def test_search_query(session: AsyncSession, value: str | None, expected: str) -> None:
    found = await session.scalar(text("SELECT published.search_query(:v)::text"), {"v": value})
    assert found == expected


async def test_searching_as_you_type(session: AsyncSession, build: Build) -> None:
    await spotify_album(session, "album", "Back in Black", "ac=AC/DC")
    await spotify_track(session, "bells", "album", "Hell's Bells", "ac=AC/DC")
    await spotify_album(session, "other", "Дебют", "bj=Björk")
    await spotify_track(session, "venus", "other", "Vénus as a Boy.mp3", "bj=Björk")
    await spotify_track(session, "black", "other", "Black Lake", "bj=Björk")
    await build()

    async def search(value: str) -> list[str]:
        found = await session.scalars(
            text(
                "SELECT source_key FROM published.tracks, published.search_query(:v) query"
                " WHERE search @@ query ORDER BY ts_rank(search, query) DESC, source_key"
            ),
            {"v": value},
        )
        return list(found)

    assert await search("ac/dc") == await search("dc hel") == await search("bell") == ["bells"]
    assert await search("bjork ven") == await search("VENUS boy mp3") == ["venus"]
    assert await search("дебю") == ["black", "venus"]
    # A word of the title weighs more than one of the release.
    assert await search("black") == ["black", "bells"]
    assert await search("ell") == await search("") == await search("...") == []
    found = await session.scalars(
        text(
            "SELECT source_key FROM published.releases"
            " WHERE search @@ published.search_query('bjork deb')"
        )
    )
    assert list(found) == []
    found = await session.scalars(
        text(
            "SELECT source_key FROM published.releases"
            " WHERE search @@ published.search_query('bjork деб')"
        )
    )
    assert list(found) == ["other"]


UYECAST = "uyecast_app"


async def _execute(dsn: str, *statements: str) -> None:
    engine = create_async_engine(dsn, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as connection:
            for statement in statements:
                await connection.execute(text(statement))
    finally:
        await engine.dispose()


async def _rights(dsn: str) -> tuple[bool, bool, bool]:
    """Whether the role may connect by a grant of its own, use the schema, read a view."""
    statement = text("""
        SELECT EXISTS (
                   SELECT FROM pg_database d, aclexplode(d.datacl) a
                   WHERE d.datname = current_database() AND a.privilege_type = 'CONNECT'
                     AND a.grantee = CAST(:role AS regrole)),
               has_schema_privilege(:role, 'published', 'USAGE'),
               has_table_privilege(:role, 'published.tracks', 'SELECT')
                   AND has_table_privilege(:role, 'published.facets', 'SELECT')
        """)
    engine = create_async_engine(dsn)
    try:
        async with engine.connect() as connection:
            row = (await connection.execute(statement, {"role": UYECAST})).one()
            return row[0], row[1], row[2]
    finally:
        await engine.dispose()


@pytest.fixture
async def uyecast_role(postgres_dsn: str) -> AsyncIterator[str]:
    """Create the role, for the whole server.

    Request it before ``scratch_dsn``, so that it is dropped after the grants there.
    """
    await _execute(postgres_dsn, f"CREATE ROLE {UYECAST}")
    yield UYECAST
    await _execute(postgres_dsn, f"DROP ROLE {UYECAST}")


async def test_the_grants_follow_the_role(
    uyecast_role: str,
    scratch_dsn: str,
) -> None:
    await run_alembic("upgrade", scratch_dsn, "head")
    assert await _rights(scratch_dsn) == (True, True, True)
    await _execute(scratch_dsn, "CREATE VIEW published.later AS SELECT 1 AS one")
    await _execute(
        scratch_dsn,
        f"SET ROLE {uyecast_role}",
        "SELECT * FROM published.later",
        "SELECT * FROM published.tracks WHERE search @@ published.search_query('x')",
    )
    with pytest.raises(ProgrammingError, match="permission denied"):
        await _execute(scratch_dsn, f"SET ROLE {uyecast_role}", "SELECT * FROM catalog.tracks")

    await run_alembic("downgrade", scratch_dsn, "ab1200000020")
    assert await _rights(scratch_dsn) == (False, False, False)


async def test_the_grants_are_applied_again_once_the_role_exists(
    postgres_dsn: str,
    scratch_dsn: str,
) -> None:
    """The documented way out when the migration ran before the role was created."""
    await run_alembic("upgrade", scratch_dsn, "head")
    await _execute(postgres_dsn, f"CREATE ROLE {UYECAST}")
    try:
        assert await _rights(scratch_dsn) == (False, False, False)
        await run_alembic("downgrade", scratch_dsn, "ab1200000020")
        await run_alembic("upgrade", scratch_dsn, "head")
        assert await _rights(scratch_dsn) == (True, True, True)
    finally:
        await _execute(scratch_dsn, f"DROP OWNED BY {UYECAST}")
        await _execute(postgres_dsn, f"DROP ROLE {UYECAST}")
