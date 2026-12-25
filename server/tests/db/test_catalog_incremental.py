"""A build writes differences only: what that must not change, and what it must not disturb."""

import asyncio
import random
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import delete, insert, select, text, update
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from tests.db.test_catalog_build import (
    CATALOG,
    UPC,
    B,
    D,
    S,
    decide,
    discogs_release,
    seed_three_sources,
    spotify_album,
)
from tests.db.test_catalog_tracks import (
    CODE,
    bandcamp_release,
    seed_four_releases,
    spotify_track,
)
from uyecat.domain.bandcamp import (
    BandcampTrack,
)
from uyecat.domain.discogs import (
    DiscogsMaster,
    ReleaseArtist,
    ReleaseLabel,
)
from uyecat.domain.errors import (
    CatalogBusyError,
)
from uyemanager.app import (
    build_catalog,
)
from uyemanager.app.build_catalog import (
    BuildCatalogUseCase,
    BuildReason,
    BuildStatusUseCase,
    CatalogBuildReport,
)
from uyemanager.app.decide import (
    DecideMatchUseCase,
)
from uyemanager.domain.catalog import (
    CatalogContent,
    CatalogKind,
    Decision,
    SourceKey,
)
from uyemanager.infra.db.catalog.models import (
    CatalogArtistRow,
    CatalogChangeRow,
    CatalogMatchDecisionRow,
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
from uyemanager.infra.db.engine import (
    create_session_factory,
)
from uyemanager.infra.db.models import (
    AlbumRow,
    ArtistRow,
    TrackRow,
)

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

Factory = async_sessionmaker[AsyncSession]
Row = tuple[Any, ...]
State = dict[str, set[Row]]

BUILT = [table for table in CATALOG if table.name != "match_decisions"]
SEEN = datetime(2026, 1, 1, tzinfo=UTC)


def build_with(factory: Factory) -> BuildCatalogUseCase:
    return BuildCatalogUseCase(lambda: SqlAlchemyCatalogUnitOfWork(factory))


@pytest.fixture
def build(
    session: AsyncSession, session_factory: Factory
) -> Callable[..., Awaitable[CatalogBuildReport]]:
    async def run(*, force: bool = False) -> CatalogBuildReport:
        await session.commit()
        return await build_with(session_factory).execute(force=force)

    return run


Build = Callable[..., Awaitable[CatalogBuildReport]]


async def rows_as_stored(factory: Factory) -> dict[str, list[Row]]:
    """Where every row is, who wrote it and whether anything has locked it since."""
    async with factory() as session:
        found = {}
        for table in BUILT:
            rows = await session.execute(
                text(f"SELECT ctid::text, xmin::text, xmax::text FROM {table.fullname}")  # noqa: S608
            )
            found[table.name] = sorted(tuple(row) for row in rows)
        return found


# -- The same result as that of a build from nothing ---------------------------------------------

# Every id is replaced by what identifies the entry: the first of its source keys. Appearances are
# numbered by artist id, so theirs is left out.
_NAMES = """
    CREATE TEMPORARY TABLE {kind}_names ON COMMIT DROP AS
    SELECT {kind}_id AS id, min(source || ':' || source_key COLLATE "C") AS known_as
    FROM catalog.{kind}_links WHERE status <> 'pending' GROUP BY 1
"""
_CONTENT = {
    "artists": "SELECT a.known_as, t.* FROM catalog.artists t JOIN artist_names a USING (id)",
    "labels": "SELECT l.known_as, t.* FROM catalog.labels t JOIN label_names l USING (id)",
    "release_groups": """
        SELECT g.known_as, t.* FROM catalog.release_groups t JOIN group_names g USING (id)""",
    "releases": """
        SELECT r.known_as, g.known_as, t.* FROM catalog.releases t JOIN release_names r USING (id)
        JOIN group_names g ON g.id = t.group_id""",
    "group_artists": """
        SELECT g.known_as, a.known_as, CASE t.role WHEN 'main' THEN t.position END AS place, t.*
        FROM catalog.group_artists t JOIN group_names g ON g.id = t.group_id
        LEFT JOIN artist_names a ON a.id = t.artist_id""",
    "release_labels": """
        SELECT r.known_as, l.known_as, t.position AS place, t.* FROM catalog.release_labels t
        JOIN release_names r ON r.id = t.release_id JOIN label_names l ON l.id = t.label_id""",
    "artist_links": """
        SELECT n.known_as, t.* FROM catalog.artist_links t
        JOIN artist_names n ON n.id = artist_id""",
    "label_links": """
        SELECT n.known_as, t.* FROM catalog.label_links t JOIN label_names n ON n.id = label_id""",
    "group_links": """
        SELECT n.known_as, t.* FROM catalog.group_links t JOIN group_names n ON n.id = group_id""",
    "release_links": """
        SELECT n.known_as, t.* FROM catalog.release_links t
        JOIN release_names n ON n.id = release_id""",
    "tracks": "SELECT t.* FROM catalog.tracks t",
    "track_links": """
        SELECT o.source, o.source_key, t.* FROM catalog.track_links t
        JOIN catalog.tracks o ON o.id = t.track_id""",
    "track_releases": """
        SELECT r.known_as, g.known_as, t.* FROM catalog.track_releases t
        JOIN release_names r ON r.id = t.release_id JOIN group_names g ON g.id = t.group_id""",
    "track_release_items": """
        SELECT o.source, o.source_key, t.position AS place, t.* FROM catalog.track_release_items t
        JOIN catalog.tracks o ON o.id = t.track_id""",
    "track_facets": "SELECT t.* FROM catalog.track_facets t",
}
_IDS = {"id", "group_id", "release_id", "artist_id", "label_id", "track_id"}


async def content(factory: Factory) -> dict[str, list[str]]:
    """Return every built table without its ids, which depend on the builds before."""
    async with factory() as session:
        for kind in CatalogKind:
            await session.execute(text(_NAMES.format(kind=kind.value)))
        found = {}
        for table, query in _CONTENT.items():
            result = await session.execute(text(query))
            names = list(result.keys())
            left_out = _IDS | ({"position"} if "place" in names else set())
            kept = [index for index, name in enumerate(names) if name not in left_out]
            found[table] = sorted(repr([row[index] for index in kept]) for row in result)
        return found


async def test_the_comparison_covers_every_table_of_the_catalog() -> None:
    assert set(_CONTENT) == {table.name for table in BUILT}


async def from_nothing(factory: Factory) -> dict[str, list[str]]:
    """Build into an empty catalog, in a transaction of tables truncated for good."""
    async with factory() as session:
        names = ", ".join(table.fullname for table in BUILT)
        await session.execute(text("SET LOCAL lock_timeout = '5s'"))
        await session.execute(text(f"TRUNCATE {names} RESTART IDENTITY"))
        await session.commit()
    await build_with(factory).execute(force=True)
    return await content(factory)


class Sources:
    """Changes the three sources at random. The few names there are make entries meet and part."""

    ARTISTS = ("Aurora", "Burial", "Cypher")
    TITLES = ("Frozen Lake", "Burning Sky", "Untrue", "Frozen Lake (Live)", "Quiet Machine")
    TRACKS = ("Archangel", "Raver", "Near Dark", "Archangel (Remix)")
    CODES = (None, None, CODE, "GBAYE0700002")
    LABELS = (None, "Hyperdub", "hyperdub records", "Rinse")
    BARCODES = (None, None, UPC, "4006381333931")

    def __init__(self, session: AsyncSession, seed: int) -> None:
        self.clock = SEEN
        self._session = session
        self._random = random.Random(seed)  # noqa: S311  (not a secret)

    def _artist(self) -> str:
        number = self._random.randrange(5)
        return f"artist{number}={self.ARTISTS[number % 3]}"

    async def spotify(self) -> None:
        pick = self._random.choice
        album = f"album{self._random.randrange(8)}"
        await spotify_album(
            self._session,
            album,
            pick(self.TITLES),
            *{self._artist() for _ in range(self._random.randint(1, 2))},
            year=pick((2006, 2007, 2012)),
            upc=pick(self.BARCODES),
            label=pick(self.LABELS),
        )
        for _ in range(self._random.randint(0, 3)):
            await spotify_track(
                self._session,
                f"track{self._random.randrange(16)}",
                album,
                pick(self.TRACKS),
                *{self._artist() for _ in range(self._random.randint(1, 2))},
                isrc=pick(self.CODES),
                duration_ms=pick((200_000, 201_000, 238_000)),
                track_number=self._random.randint(1, 5),
            )

    async def discogs(self) -> None:
        number = self._random.randrange(5)
        await SqlAlchemyDiscogsRepository(self._session).upsert_masters(
            [DiscogsMaster(id=1 + number % 2, title=self.TITLES[number % 2], year=2006)]
        )
        await discogs_release(
            self._session,
            1 + self._random.randrange(8),
            self._random.choice(self.TITLES),
            ReleaseArtist(name=self.ARTISTS[number % 3], artist_id=70 + number),
            ReleaseArtist(name="Guest", artist_id=90, role="Featuring", is_extra=True),
            barcode=self._random.choice(self.BARCODES) or "",
            master_id=self._random.choice((None, 1 + number % 2)),
            labels=(ReleaseLabel(name="Hyperdub", label_id=9, catno=f"HDB{number}"),),
        )

    async def bandcamp(self) -> None:
        await bandcamp_release(
            self._session,
            *(
                BandcampTrack(title, id=900 + i, duration_seconds=238)
                for i, title in enumerate(self._random.sample(self.TRACKS, 2))
            ),
            key=500 + self._random.randrange(3),
            is_label=self._random.random() < 0.3,
            title=self._random.choice(self.TITLES),
            artist=self._random.choice(self.ARTISTS),
            upc=self._random.choice(self.BARCODES) or "",
            label=self._random.choice(self.LABELS) or "",
            tags=tuple(self._random.sample(("dubstep", "Dubstep", "garage"), 2)),
        )

    async def lose(self) -> None:
        table, key = self._random.choice(
            (
                ("spotify.albums", "id"),
                ("spotify.tracks", "id"),
                ("discogs.releases", "id"),
                ("bandcamp.releases", "id"),
            )
        )
        await self._session.execute(
            text(
                f"DELETE FROM {table} WHERE {key} ="  # noqa: S608
                f" (SELECT {key} FROM {table} ORDER BY {key} OFFSET :skipped LIMIT 1)"
            ),
            {"skipped": self._random.randrange(6)},
        )

    async def decision(self) -> None:
        row = CatalogMatchDecisionRow
        if self._random.random() < 0.3:
            await self._session.execute(delete(row))
            return
        kind, first, second = self._random.choice(
            (
                (CatalogKind.artist, SourceKey(S, "artist0"), SourceKey(D, "70")),
                (CatalogKind.artist, SourceKey(S, "artist0"), SourceKey(S, "artist3")),
                (CatalogKind.label, SourceKey(S, "hyperdub"), SourceKey(D, "9")),
                (CatalogKind.group, SourceKey(S, "album0"), SourceKey(D, "master:1")),
                (CatalogKind.release, SourceKey(S, "album1"), SourceKey(B, "album:500")),
            )
        )
        await self._session.execute(delete(row).where(row.entity_type == kind.value))
        await decide(self._session, kind, first, second, self._random.choice(list(Decision)))

    async def change(self) -> None:
        kinds = [self.spotify] * 4 + [self.discogs] * 3 + [self.bandcamp, self.lose, self.decision]
        await self._random.choice(kinds)()
        self.clock += timedelta(hours=1)
        await see_everything(self._session, self.clock)


async def see_everything(
    session: AsyncSession,
    now: datetime,
    sources: tuple[str, ...] = ("spotify", "discogs", "bandcamp"),
) -> None:
    """Record that a task has met what is stored, as a scan does with what it stores."""
    task = uuid4()
    await session.execute(
        text(
            "INSERT INTO ops.tasks (id, source, kind, params, status, started_at, counters)"
            " VALUES (:task, 'spotify', 'saved_albums', '{}', 'succeeded', :now, '{}')"
        ),
        {"task": task, "now": now},
    )
    for schema, entity_type, table in (
        ("spotify", "'artist'::public.entity_type", "artists"),
        ("spotify", "'album'::public.entity_type", "albums"),
        ("spotify", "'track'::public.entity_type", "tracks"),
        ("discogs", "'artist'", "artists"),
        ("discogs", "'label'", "labels"),
        ("discogs", "'release'", "releases"),
        ("bandcamp", "'account'", "accounts"),
        ("bandcamp", "item_type", "releases"),
    ):
        if schema not in sources:
            continue
        role = "'discovered'::public.task_entity_role" if schema == "spotify" else "'discovered'"
        await session.execute(
            text(
                f"INSERT INTO {schema}.task_entities"  # noqa: S608
                " (task_id, entity_type, entity_id, role, first_seen_at, last_seen_at)"
                f" SELECT :task, {entity_type}, id, {role}, :now, :now FROM {schema}.{table}"
            ),
            {"task": task, "now": now},
        )


@pytest.mark.parametrize("seed", range(3))
async def test_it_ends_up_as_a_build_from_nothing_would(
    session: AsyncSession, session_factory: Factory, build: Build, seed: int
) -> None:
    sources = Sources(session, seed)
    for _ in range(2):
        for changes in (6, 1, 3):
            for _ in range(changes):
                await sources.change()
            await build()
        grown = await content(session_factory)
        assert grown == await from_nothing(session_factory)
        assert grown["track_links"]


# -- Only differences are written ----------------------------------------------------------------


async def test_an_unchanged_catalog_is_not_touched(
    session: AsyncSession, session_factory: Factory, build: Build
) -> None:
    await seed_three_sources(session)
    await seed_four_releases(session)
    first = await build()
    before = await rows_as_stored(session_factory)
    assert all(before.values())

    again = await build(force=True)

    assert not again.skipped
    assert again.counters == first.counters
    assert await rows_as_stored(session_factory) == before


async def test_values_can_move_between_rows_that_must_differ(
    session: AsyncSession, build: Build
) -> None:
    """A group lists an artist once, and here two of them change places."""
    await spotify_album(session, "a", "Frozen Lake", "x=Aurora", "y=Burial")
    await build()
    await spotify_album(session, "a", "Frozen Lake", "y=Burial", "x=Aurora")
    await build()
    names = await session.scalars(text("SELECT name FROM catalog.group_artists ORDER BY position"))
    assert list(names) == ["Burial", "Aurora"]


SENTINEL = "'sentinel:1A'::tsvector"


async def searches(session: AsyncSession) -> dict[str, bool]:
    """Which tracks and releases still have the search text a test has put there."""
    found = await session.execute(
        text(
            f"SELECT source_key, search = {SENTINEL} FROM catalog.tracks UNION ALL"  # noqa: S608
            f" SELECT source_key, search = {SENTINEL} FROM catalog.track_releases"
        )
    )
    return dict(found.tuples().all())


async def test_the_search_text_is_computed_where_a_name_has_changed(
    session: AsyncSession, build: Build, monkeypatch: pytest.MonkeyPatch
) -> None:
    for album in ("one", "two"):
        await spotify_album(session, album, f"Album {album}", "x=Aurora")
        await spotify_track(session, f"{album} track", album, f"Song {album}", "x=Aurora")
    await build()
    await session.execute(text(f"UPDATE catalog.tracks SET search = {SENTINEL}"))  # noqa: S608
    await session.execute(
        text(f"UPDATE catalog.track_releases SET search = {SENTINEL}")  # noqa: S608
    )

    # The track is found by the name of its release too.
    await spotify_album(session, "one", "Another name", "x=Aurora")
    await build(force=True)
    assert await searches(session) == {
        "one": False,
        "one track": False,
        "two": True,
        "two track": True,
    }
    found = await session.scalar(
        text(
            "SELECT source_key FROM published.tracks"
            " WHERE search @@ published.search_query('another')"
        )
    )
    assert found == "one track"

    monkeypatch.setattr(build_catalog, "RULES_VERSION", build_catalog.RULES_VERSION + 1)
    await build()
    assert not any((await searches(session)).values())


async def test_tracks_are_left_alone_when_only_discogs_or_a_decision_changes(
    session: AsyncSession,
    session_factory: Factory,
    build: Build,
) -> None:
    await seed_four_releases(session)
    await see_everything(session, SEEN)
    first = await build()
    # Whatever a build writes of the tracks undoes this.
    await session.execute(text("UPDATE catalog.track_facets SET tracks = 0"))

    await discogs_release(session, 7, "Nothing Alike", ReleaseArtist(name="Zoe", artist_id=7))
    await see_everything(session, SEEN, ("discogs",))
    second = await build()
    assert set(await session.scalars(text("SELECT tracks FROM catalog.track_facets"))) == {0}
    assert {k: v for k, v in second.counters.items() if "track" in k} == {
        k: v for k, v in first.counters.items() if "track" in k
    }
    assert second.counters["artists"] == first.counters["artists"] + 1

    # This one takes an artist of the tracks apart, so it reaches them.
    reject = (SourceKey(S, "bur"), SourceKey(B, "50:burial"))
    await decide(session, CatalogKind.artist, *reject, Decision.reject)
    await build()
    counts = set(await session.scalars(text("SELECT tracks FROM catalog.track_facets")))
    assert 0 not in counts
    await session.commit()
    assert await content(session_factory) == await from_nothing(session_factory)


# -- Living with others --------------------------------------------------------------------------


async def test_nobody_waits_for_a_build(
    session: AsyncSession,
    session_factory: Factory,
    build: Build,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await seed_three_sources(session)
    await seed_four_releases(session)
    await see_everything(session, SEEN)
    await build()
    before = await content(session_factory)
    await spotify_album(session, "untrue", "Untrue (Final)", "bur=Burial Two", label="Rinse")
    await session.execute(text("DELETE FROM discogs.releases WHERE id = 3"))
    await session.commit()
    write = SqlAlchemyCatalogStore.write
    impatient = async_sessionmaker(session_factory.kw["bind"], expire_on_commit=False)
    seen: list[dict[str, list[str]]] = []

    async def meanwhile(self: SqlAlchemyCatalogStore, wanted: CatalogContent) -> int:
        """Everything is written, nothing is committed."""
        appearances = await write(self, wanted)
        async with asyncio.timeout(10):
            seen.append(await content(impatient))
            assert (await status(session_factory)).due
            async with impatient() as scan:
                await spotify_album(scan, "halo", "Street Halo", "bur=Burial", label="Hyperdub")
                await see_everything(scan, SEEN)
                await scan.commit()
        return appearances

    with monkeypatch.context() as patch:
        patch.setattr(SqlAlchemyCatalogStore, "write", meanwhile)
        await build()

    assert seen == [before]
    assert await content(session_factory) != before
    # The build has not seen what was scanned meanwhile, and does not claim so.
    assert (await status(session_factory)).reasons == (BuildReason.sources,)
    await build()
    assert await content(session_factory) == await from_nothing(session_factory)


async def test_two_builds_take_turns(
    session: AsyncSession, session_factory: Factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    await seed_three_sources(session)
    await seed_four_releases(session)
    await see_everything(session, SEEN)
    await session.commit()
    running = 0
    load = SqlAlchemyCatalogStore.load_snapshot

    async def alone(self: SqlAlchemyCatalogStore) -> Any:  # noqa: ANN401
        nonlocal running
        running += 1
        assert running == 1
        await asyncio.sleep(0.2)
        found = await load(self)
        running -= 1
        return found

    monkeypatch.setattr(SqlAlchemyCatalogStore, "load_snapshot", alone)
    reports = await asyncio.gather(
        *(build_with(session_factory).execute(force=True) for _ in range(2)), return_exceptions=True
    )
    # The second waits a few seconds for the first, and gives up after that.
    done = [report for report in reports if isinstance(report, CatalogBuildReport)]
    assert done
    assert all(isinstance(r, (CatalogBuildReport, CatalogBusyError)) for r in reports)
    assert len({tuple(report.counters.items()) for report in done}) == 1
    assert await content(session_factory) == await from_nothing(session_factory)


@pytest.fixture
async def app_role(engine: AsyncEngine, migrated_database: str) -> AsyncIterator[Factory]:
    """Sessions of a role with the rights of a server: no TRUNCATE, no DDL, no ownership.

    It may read only the source tables that announce their changes, so a build that starts to
    read another one fails here.
    """
    role = "catalog_test_app"
    async with engine.begin() as connection:
        watched = await connection.scalars(
            text(
                "SELECT tgrelid::regclass::text FROM pg_trigger"
                " WHERE tgname = 'note_catalog_change'"
            )
        )
        tables = ", ".join(watched)
        for statement in (
            f"DROP ROLE IF EXISTS {role}",
            f"CREATE ROLE {role}",
            f"GRANT USAGE ON SCHEMA spotify, discogs, bandcamp, catalog, ops, published TO {role}",
            f"GRANT SELECT ON {tables} TO {role}",
            f"GRANT SELECT, INSERT, UPDATE, DELETE ON ops.tasks TO {role}",
            f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA catalog TO {role}",
            f"REVOKE INSERT, UPDATE, DELETE ON catalog.match_decisions FROM {role}",
            f"GRANT USAGE ON ALL SEQUENCES IN SCHEMA catalog TO {role}",
        ):
            await connection.execute(text(statement))
    limited = create_async_engine(
        migrated_database, connect_args={"server_settings": {"role": role}}
    )
    try:
        yield create_session_factory(limited)
    finally:
        await limited.dispose()
        async with engine.begin() as connection:
            await connection.execute(text(f"DROP OWNED BY {role}"))
            await connection.execute(text(f"DROP ROLE {role}"))


async def test_reading_and_writing_rows_is_all_a_build_needs(
    session: AsyncSession, session_factory: Factory, app_role: Factory
) -> None:
    async with app_role() as limited:
        for forbidden in ("TRUNCATE catalog.artists CASCADE", "CREATE TABLE catalog.mine ()"):
            with pytest.raises(ProgrammingError, match="permission denied"):
                await limited.execute(text(forbidden))
            await limited.rollback()
    await seed_three_sources(session)
    await seed_four_releases(session)
    await see_everything(session, SEEN)
    await session.commit()
    await build_with(app_role).execute()

    await spotify_album(session, "halo", "Other Halo", "bur=Burial")
    await session.execute(text("DELETE FROM discogs.releases WHERE id = 3"))
    await session.commit()
    report = await build_with(app_role).execute()

    assert not report.skipped
    assert (await build_with(app_role).execute()).skipped
    assert await content(session_factory) == await from_nothing(session_factory)


# -- Whether a build is due ----------------------------------------------------------------------


def uows(factory: Factory) -> Callable[[], SqlAlchemyCatalogUnitOfWork]:
    return lambda: SqlAlchemyCatalogUnitOfWork(factory)


async def status(factory: Factory) -> build_catalog.BuildStatus:
    return await BuildStatusUseCase(uows(factory)).execute()


async def test_a_build_with_nothing_to_do_is_skipped(
    session: AsyncSession, session_factory: Factory, build: Build
) -> None:
    assert (await status(session_factory)).reasons == (BuildReason.first,)
    await seed_three_sources(session)
    first = await build()
    assert (first.skipped, first.counters["groups"]) == (False, 3)
    now = await status(session_factory)
    assert (now.due, now.built_at) == (False, first.built_at)

    second = await build()

    assert (second.skipped, second.task_id, second.counters) == (True, None, {})
    assert second.built_at == first.built_at
    assert await session.scalar(text("SELECT count(*) FROM ops.tasks")) == 1
    assert not (await build(force=True)).skipped


async def test_a_failed_build_stays_due(
    session: AsyncSession,
    session_factory: Factory,
    build: Build,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await build()
    await seed_three_sources(session)
    await session.commit()

    async def fail(*_: object) -> int:
        raise RuntimeError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(SqlAlchemyCatalogStore, "write", fail)
        with pytest.raises(RuntimeError):
            await build()
    assert (await status(session_factory)).reasons == (BuildReason.sources,)
    assert not (await build()).skipped


CHANGES = (
    "UPDATE spotify.artists SET name = 'Other'",
    "UPDATE spotify.tracks SET duration_ms = 1",
    "DELETE FROM spotify.album_tracks",
    "DELETE FROM spotify.artist_genres",
    "DELETE FROM spotify.album_images",
    "INSERT INTO discogs.release_listings (target_type, target_id, release_id, role)"
    " VALUES ('artist', 77, 2, 'Appearance')",
    "DELETE FROM discogs.releases WHERE id = 1",
    "UPDATE bandcamp.release_tags SET tag = 'other'",
    "DELETE FROM ops.tasks",  # and with a task the first sighting of what it saw
    "TRUNCATE spotify.track_artists",
)


async def test_a_change_of_what_is_read_makes_a_build_due(
    session: AsyncSession, session_factory: Factory, build: Build
) -> None:
    await seed_three_sources(session)
    await seed_four_releases(session)
    await see_everything(session, SEEN)
    await build()

    for statement in CHANGES:
        result = await session.execute(text(statement))
        assert getattr(result, "rowcount", 0), statement
        await session.rollback()
        assert not (await status(session_factory)).due

        await session.execute(text(statement))
        assert not (await status(session_factory)).due
        await session.commit()
        assert (await status(session_factory)).reasons == (BuildReason.sources,), statement
        await session.execute(delete(CatalogChangeRow))  # as a build does
        await session.commit()


async def test_decisions_make_a_build_due(
    session: AsyncSession, session_factory: Factory, build: Build
) -> None:
    await seed_three_sources(session)
    pair = (CatalogKind.artist, "spotify:bur", "discogs:77")
    use_case = DecideMatchUseCase(uows(session_factory))

    async def reject() -> None:
        await use_case.decide(*pair, Decision.reject)

    async def forget() -> None:
        await use_case.undecide(*pair)

    for change in (reject, forget):
        await build()
        assert not (await status(session_factory)).due
        await change()
        assert (await status(session_factory)).reasons == (BuildReason.decisions,)


async def test_new_rules_make_a_build_due(
    session_factory: Factory, build: Build, monkeypatch: pytest.MonkeyPatch
) -> None:
    await build()
    monkeypatch.setattr(build_catalog, "RULES_VERSION", build_catalog.RULES_VERSION + 1)
    assert (await status(session_factory)).reasons == (BuildReason.rules,)
    assert not (await build()).skipped
    assert (await build()).skipped


async def test_what_no_build_reads_makes_none_due(
    session: AsyncSession, session_factory: Factory, build: Build
) -> None:
    await seed_three_sources(session)
    await build()
    for statement in (
        "INSERT INTO spotify.rate_limits (endpoint_group, endpoint, resets_at, observed_at)"
        " VALUES ('x', 'x', now(), now())",
        "INSERT INTO ops.tasks (id, source, kind, params, status, started_at, counters)"
        " VALUES (gen_random_uuid(), 'spotify', 'saved_albums', '{}', 'failed', now(), '{}')",
    ):
        await session.execute(text(statement))
    await session.commit()
    assert not (await status(session_factory)).due


async def test_a_transaction_announces_itself_once_per_source(session: AsyncSession) -> None:
    await seed_three_sources(session)
    await session.commit()
    await session.execute(delete(CatalogChangeRow))
    await session.commit()

    await spotify_album(session, "one", "Frozen Lake", "x=Aurora")
    async with session.begin_nested() as savepoint:
        await discogs_release(session, 9, "Frozen Lake")
        await savepoint.rollback()
    await discogs_release(session, 9, "Frozen Lake")
    await spotify_album(session, "two", "Frozen Lake", "x=Aurora")
    await session.commit()

    origins = await session.scalars(select(CatalogChangeRow.origin))
    assert sorted(origins) == ["discogs", "spotify"]


# -- When an entry was added ---------------------------------------------------------------------


async def added(session: AsyncSession) -> dict[str, set[datetime]]:
    await session.commit()
    found = {}
    for table in ("artists", "labels", "release_groups", "releases", "tracks"):
        dates = await session.scalars(text(f"SELECT added_at FROM catalog.{table}"))  # noqa: S608
        found[table] = set(dates)
    return found


async def test_an_entry_is_as_old_as_the_first_sighting_of_any_source(
    session: AsyncSession, build: Build
) -> None:
    later = SEEN + timedelta(days=30)
    await spotify_album(session, "a", "Frozen Lake", "x=Aurora", upc=UPC, label="Rinse")
    await spotify_track(session, "t", "a", "Distant Thunder", "x=Aurora")
    await see_everything(session, SEEN)
    await build()
    everything = ("artists", "labels", "release_groups", "releases", "tracks")
    assert await added(session) == {table: {SEEN} for table in everything}

    # A copy from another source, met later, changes nothing; what is new is newer.
    await bandcamp_release(
        session,
        BandcampTrack("Distant Thunder", id=1, duration_seconds=238),
        artist="Aurora",
        title="Frozen Lake",
        upc=UPC,
        label="Hyperdub",
    )
    await see_everything(session, later)
    await build()
    assert await added(session) == {table: {SEEN} for table in everything} | {
        "labels": {SEEN, later}
    }

    # The sources taken apart, the copy is as new as it is.
    pair = (SourceKey(S, "a"), SourceKey(B, "album:500"))
    await decide(session, CatalogKind.group, *pair, Decision.reject)
    await decide(session, CatalogKind.release, *pair, Decision.reject)
    await build()
    assert (await added(session))["releases"] == {SEEN, later}
    assert (await added(session))["release_groups"] == {SEEN, later}


async def test_without_a_sighting_the_first_date_stays(session: AsyncSession, build: Build) -> None:
    await spotify_album(session, "a", "Frozen Lake", "x=Aurora", label="Rinse")
    await spotify_track(session, "t", "a", "Song", "x=Aurora")
    await session.execute(update(AlbumRow).values(fetched_at=SEEN))
    await session.execute(update(TrackRow).values(fetched_at=SEEN))
    await session.execute(update(ArtistRow).values(fetched_at=None))
    await build()
    first = await added(session)
    assert first["releases"] == first["release_groups"] == first["labels"] == {SEEN}
    assert first["tracks"] == {SEEN}
    (artist,) = first["artists"]
    assert artist > SEEN  # nothing is known, so it is the time of the build

    # A fetch moves the dates of the source.
    for model in (AlbumRow, TrackRow, ArtistRow):
        await session.execute(update(model).values(fetched_at=SEEN + timedelta(days=9)))
    await build()
    assert await added(session) == first


async def test_the_newest_are_found_through_the_index(session: AsyncSession) -> None:
    await session.execute(
        insert(CatalogArtistRow),
        [{"name": str(i), "added_at": SEEN + timedelta(days=i // 2)} for i in range(5000)],
    )
    await session.execute(text("ANALYZE catalog.artists"))
    page = (
        "SELECT id FROM catalog.artists WHERE (added_at, id) < (:added_at, :id)"
        " ORDER BY added_at DESC, id DESC LIMIT 10"
    )
    plan = await session.scalars(
        text(f"EXPLAIN {page}"), {"added_at": SEEN + timedelta(days=1000), "id": 1}
    )
    assert "Index Only Scan Backward using ix_artists_added_at" in " ".join(plan)
