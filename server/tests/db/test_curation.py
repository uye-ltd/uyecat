"""The user's own data against a real database: what keeps it, and what it changes."""

from dataclasses import replace

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from tests.db.test_browse import (
    catalog_of,
)
from tests.db.test_catalog_build import (
    Build,
    Factory,
    build,
    ids,
    seed_three_sources,
)
from uyecat.domain.models import (
    TaskSource,
)
from uyemanager.app.browse import (
    BrowseCatalogUseCase,
)
from uyemanager.app.curation import (
    CurationUseCase,
)
from uyemanager.app.decide import (
    DecideMatchUseCase,
)
from uyemanager.domain.browse import (
    EntryFilter,
    EntryNotFoundError,
    EntrySort,
    ReleaseFilter,
    ReleaseSort,
)
from uyemanager.domain.catalog import (
    CatalogKind,
    CatalogSource,
    Decision,
)
from uyemanager.domain.curation import (
    CurationKind,
    KindCounts,
    OwnChange,
    OwnFilter,
)
from uyemanager.infra.db.catalog.models import (
    CatalogArtistLinkRow,
    CatalogGroupLinkRow,
    CatalogTrackLinkRow,
)
from uyemanager.infra.db.catalog.uow import (
    SqlAlchemyCatalogUnitOfWork,
)
from uyemanager.infra.db.curation.links import (
    hidden_keys,
)
from uyemanager.infra.db.curation.uow import (
    SqlAlchemyCurationUnitOfWork,
)
from uyemanager.infra.db.engine import (
    create_session_factory,
)
from uyemanager.infra.db.jobs.uow import (
    SqlAlchemyJobUnitOfWork,
)
from uyemanager.jobs.models import (
    Goal,
    Subject,
)

__all__ = ["build"]

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

ARTIST, GROUP, TRACK = CurationKind.artist, CurationKind.group, CurationKind.track


def own_of(factory: Factory) -> CurationUseCase:
    return CurationUseCase(lambda: SqlAlchemyCurationUnitOfWork(factory))


async def artist_of(session: AsyncSession, source: str, key: str) -> int:
    return (await ids(session, CatalogArtistLinkRow))[source, key]


async def artist_names(catalog: BrowseCatalogUseCase, own: OwnFilter) -> list[str]:
    page = await catalog.entries(
        CatalogKind.artist, EntryFilter(own=own), EntrySort.name, cursor=None, limit=50
    )
    return [item.entry.name for item in page.items]


async def test_own_data_is_read_filtered_and_outlives_a_rebuild(
    session: AsyncSession, session_factory: Factory, build: Build
) -> None:
    await seed_three_sources(session)
    await build()
    own, catalog = own_of(session_factory), catalog_of(session_factory)
    burial = await artist_of(session, "spotify", "bur")

    await own.change(ARTIST, burial, OwnChange(favourite=True, note="Saw him once"))
    await own.add_tag(ARTIST, burial, "  Night   Bus ")
    data = await own.add_tag(ARTIST, burial, "NIGHT bus")
    await build()

    assert (data.favourite, data.hidden, data.tags) == (True, False, ("Night Bus",))
    assert (await own.show(ARTIST, burial)).note == "Saw him once"
    assert await artist_names(catalog, OwnFilter(tag="night BUS")) == ["Burial"]
    assert await artist_names(catalog, OwnFilter(favourite=True)) == ["Burial"]
    assert "Burial" not in await artist_names(catalog, OwnFilter(favourite=False))
    page = await catalog.entries(
        CatalogKind.artist, EntryFilter("burial"), EntrySort.name, cursor=None, limit=5
    )
    marks = page.items[0].marks
    assert (marks.favourite, marks.noted, marks.tags) == (True, True, ("Night Bus",))
    summary = await own.summary()
    assert summary.favourites == KindCounts(artists=1)
    assert [(tag.tag, tag.counts) for tag in summary.tags] == [("Night Bus", KindCounts(artists=1))]

    await own.change(ARTIST, burial, OwnChange(favourite=False, note=""))
    await own.remove_tag(ARTIST, burial, "night bus")

    assert await own.summary() == replace(summary, tags=(), favourites=KindCounts())
    with pytest.raises(EntryNotFoundError):
        await own.show(ARTIST, 10**9)


async def test_hidden_entries_leave_lists_and_search_until_asked_for(
    session: AsyncSession, session_factory: Factory, build: Build
) -> None:
    await seed_three_sources(session)
    await build()
    own, catalog = own_of(session_factory), catalog_of(session_factory)
    burial = await artist_of(session, "spotify", "bur")
    untrue = (await ids(session, CatalogGroupLinkRow))["spotify", "untrue"]
    track = await session.scalar(select(CatalogTrackLinkRow.track_id).limit(1))
    assert track is not None

    await own.change(ARTIST, burial, OwnChange(hidden=True))
    await own.change(GROUP, untrue, OwnChange(hidden=True))
    await own.change(TRACK, track, OwnChange(hidden=True))

    assert "Burial" not in await artist_names(catalog, OwnFilter())
    assert await artist_names(catalog, OwnFilter(hidden=True)) == ["Burial"]
    releases = await catalog.releases(ReleaseFilter(), ReleaseSort.name, cursor=None, limit=50)
    assert untrue not in [item.id for item in releases.items]
    shown = await catalog.tracks(None, cursor=None, limit=50)
    assert track not in [item.id for item in shown.items]
    only = await catalog.tracks(None, OwnFilter(hidden=True), cursor=None, limit=50)
    assert [item.id for item in only.items] == [track]
    found = await catalog.search("burial", limit=5)
    assert found.artists == []
    found = await catalog.search("untrue", limit=5)
    assert untrue not in [item.id for item in found.releases]
    assert (await catalog.entry(CatalogKind.artist, burial)).facts.entry.name == "Burial"


async def test_merged_entries_have_the_data_of_both_and_split_ones_keep_it(
    session: AsyncSession, session_factory: Factory, build: Build
) -> None:
    await seed_three_sources(session)
    await build()
    own = own_of(session_factory)
    decide = DecideMatchUseCase(lambda: SqlAlchemyCatalogUnitOfWork(session_factory))
    burial = ("spotify:bur", "discogs:77")
    await decide.decide(CatalogKind.artist, *burial, Decision.reject)
    await decide.decide(CatalogKind.artist, "bandcamp:50:burial", burial[1], Decision.reject)
    await decide.decide(CatalogKind.artist, "bandcamp:50:burial", burial[0], Decision.reject)
    await build()
    first = await artist_of(session, "spotify", "bur")
    second = await artist_of(session, "discogs", "77")
    assert first != second
    await own.change(ARTIST, first, OwnChange(favourite=True, note="one"))
    await own.add_tag(ARTIST, first, "a")
    await own.change(ARTIST, second, OwnChange(note="two"))
    await own.add_tag(ARTIST, second, "b")

    await decide.decide(CatalogKind.artist, *burial, Decision.confirm)
    await build()
    merged = await own.show(ARTIST, await artist_of(session, "spotify", "bur"))

    assert (merged.favourite, merged.tags, merged.note) == (True, ("a", "b"), "one\n\ntwo")

    # What is set on the merged entry is set on both, so both keep it when taken apart.
    await own.change(
        ARTIST,
        await artist_of(session, "spotify", "bur"),
        OwnChange(favourite=True, hidden=True, note="both"),
    )
    merged_id = await artist_of(session, "spotify", "bur")
    await own.add_tag(ARTIST, merged_id, "a")
    await own.add_tag(ARTIST, merged_id, "b")
    await decide.decide(CatalogKind.artist, *burial, Decision.reject)
    await build()

    for source, key in (("spotify", "bur"), ("discogs", "77")):
        part = await own.show(ARTIST, await artist_of(session, source, key))
        assert (part.favourite, part.hidden, part.note) == (True, True, "both")
        assert part.tags == ("a", "b")


async def test_scans_pass_over_hidden_artists_and_their_later_records(
    session: AsyncSession, session_factory: Factory, build: Build
) -> None:
    await seed_three_sources(session)
    await build()
    own = own_of(session_factory)
    burial = await artist_of(session, "spotify", "bur")
    await own.change(ARTIST, burial, OwnChange(hidden=True))

    hidden = await session.scalars(hidden_keys(ARTIST, CatalogSource.spotify))
    assert list(hidden) == ["bur"]
    hidden = await session.scalars(hidden_keys(ARTIST, CatalogSource.discogs))
    assert list(hidden) == ["77"]
    subjects = {
        TaskSource.spotify: Subject("bur", "Burial", ""),
        TaskSource.discogs: Subject("77", "Burial", ""),
    }
    async with SqlAlchemyJobUnitOfWork(session_factory) as uow:
        found = await uow.hidden.sources(Goal.artist_releases, subjects)
        label = await uow.hidden.sources(Goal.label_releases, subjects)
    assert found == {TaskSource.spotify, TaskSource.discogs}
    assert label == frozenset()


async def test_writing_needs_no_more_than_the_rights_of_the_application(
    session: AsyncSession, build: Build, app_dsn: str
) -> None:
    await seed_three_sources(session)
    await build()
    burial = await artist_of(session, "spotify", "bur")
    engine = create_async_engine(app_dsn)
    try:
        factory = create_session_factory(engine)
        own = own_of(factory)
        await own.change(ARTIST, burial, OwnChange(favourite=True, note="x"))
        await own.add_tag(ARTIST, burial, "tag")
        await own.summary()
        await own.remove_tag(ARTIST, burial, "tag")
        await own.change(ARTIST, burial, OwnChange(favourite=False, note=""))
        await catalog_of(factory).tracks(
            None, OwnFilter(tag="tag", favourite=True), cursor=None, limit=5
        )
    finally:
        await engine.dispose()
