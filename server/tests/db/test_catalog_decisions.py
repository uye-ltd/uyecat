"""`catalog review|link|reject|undecide` against a real database."""

import asyncio
import json
from collections.abc import Awaitable, Callable
from datetime import date

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from typer.testing import CliRunner

from tests.conftest import (
    make_settings,
)
from tests.db.test_catalog_build import (
    UPC,
    discogs_release,
    spotify_album,
)
from uyecat.domain.bandcamp import (
    BandcampAccount,
    BandcampItemType,
    BandcampRelease,
    BandcampTrack,
)
from uyecat.domain.discogs import (
    ReleaseArtist,
    ReleaseLabel,
)
from uyemanager.cli.app import (
    app,
)
from uyemanager.core.settings import (
    DbSettings,
    Settings,
)
from uyemanager.infra.db.bandcamp.repository import (
    SqlAlchemyBandcampRepository,
)
from uyemanager.infra.db.catalog.models import (
    CatalogMatchDecisionRow,
)
from uyemanager.infra.db.models import (
    Base,
)

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

TABLES = ", ".join(table.fullname for table in reversed(Base.metadata.sorted_tables))
Work = Callable[[AsyncSession], Awaitable[object]]

# Spelled so that nothing of it can come from the Spotify or Bandcamp side.
DISCOGS_CONTENT = ("AURORA", "Zebra", "NORTHERN", "Quagga", "CATNO", "Ruritania", "Okapi")


def in_database(dsn: str, work: Work) -> object:
    async def main() -> object:
        engine = create_async_engine(dsn)
        try:
            async with AsyncSession(engine) as session:
                result = await work(session)
                await session.commit()
                return result
        finally:
            await engine.dispose()

    return asyncio.run(main())


async def seed(session: AsyncSession) -> None:
    """Suggestions of every kind, each with a Discogs side."""
    await session.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
    # By name only: an artist, and a label whose key has a space.
    await spotify_album(
        session, "lake", "Frozen [Lake]", "x=Aurora", "y=Beth", label="Northern Lights Records"
    )
    await discogs_release(
        session,
        1,
        "Zebra Crossing",
        ReleaseArtist(name="AURORA (3)", artist_id=5, anv="Okapi"),
        country="Ruritania",
        labels=(ReleaseLabel(name="NORTHERN Lights", label_id=6, catno="CATNO1"),),
    )
    # One code on two Discogs releases of two works: groups, and nothing to choose by.
    await spotify_album(session, "box", "Plain Songs", "z=Carol", upc=UPC)
    for number in (2, 3):
        await discogs_release(
            session, number, f"Quagga {number}", ReleaseArtist(name="Dee", artist_id=8), barcode=UPC
        )
    # The same code twice within one work: releases.
    other = "5060003470038"
    await spotify_album(session, "twice", "Open Water", "w=Edith", upc=other)
    for number in (11, 12):
        await discogs_release(
            session,
            number,
            "Open Water",
            ReleaseArtist(name="Edith", artist_id=9),
            barcode=other,
            master_id=7,
        )
    bandcamp = SqlAlchemyBandcampRepository(session)
    await bandcamp.upsert_accounts(
        [
            BandcampAccount(id=50, name="Northern Lights", is_label=True, host="nl.example.com"),
            BandcampAccount(id=51, name="The Solo"),
        ]
    )
    await bandcamp.upsert_release(
        BandcampRelease(
            BandcampItemType.album,
            500,
            50,
            title="Distant Shore",
            artist="Aurora",
            release_date=date(2010, 1, 1),
            url="https://nl.example.com/album/distant",
            label="Other: Imprint",
            tracks=(BandcampTrack(title="One", artist="Guest feat. Someone"),),
        )
    )
    await bandcamp.upsert_release(BandcampRelease(BandcampItemType.track, 501, 51, title="Alone"))
    # Joins the Spotify album by the code, and stands for both in the question about groups.
    await bandcamp.upsert_release(
        BandcampRelease(
            BandcampItemType.album,
            502,
            51,
            title="Plain Songs",
            artist="Carol",
            upc=UPC,
            release_date=date(2007, 1, 1),
            url="https://solo.example.com/album/plain",
        )
    )


@pytest.fixture
def database(migrated_database: str, monkeypatch: pytest.MonkeyPatch) -> str:
    in_database(migrated_database, seed)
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
        raise AssertionError("a catalog command tried to send an HTTP request")

    monkeypatch.setattr(httpx.AsyncClient, "send", refuse)
    return migrated_database


def run(*arguments: str, code: int = 0) -> str:
    result = CliRunner().invoke(app, ["catalog", *arguments])
    assert result.exit_code == code, result.output
    return result.output


def run_json(*arguments: str) -> dict[str, object]:
    result = CliRunner().invoke(app, ["--output-format", "json", "catalog", *arguments])
    assert result.exit_code == 0, result.output
    loaded: dict[str, object] = json.loads(result.output)
    return loaded


def decisions(dsn: str) -> list[tuple[str, ...]]:
    row = CatalogMatchDecisionRow

    async def read(session: AsyncSession) -> list[tuple[str, ...]]:
        found = await session.execute(
            select(
                row.entity_type,
                row.left_source,
                row.left_key,
                row.right_source,
                row.right_key,
                row.decision,
            )
        )
        return [tuple(r) for r in found]

    found = in_database(dsn, read)
    assert isinstance(found, list)
    return found


@pytest.mark.usefixtures("database")
def test_review_shows_nothing_of_discogs_but_ids_and_links() -> None:
    run("build")

    shown = run("review", "--limit", "100")
    as_json = run_json("review", "--limit", "100")

    for output in (shown, json.dumps(as_json)):
        for word in DISCOGS_CONTENT:
            assert word not in output
        for page in ("artist/5", "label/6", "release/2", "release/11"):
            assert f"https://www.discogs.com/{page}" in output
        # The other sides are named.
        for name in ("Aurora", "northern lights", "Plain Songs", "Carol", "Open Water"):
            assert name in output
    assert "bandcamp:album:502  Plain Songs by Carol (2007)  https://solo.example.com/" in shown
    pairs = as_json["pairs"]
    assert isinstance(pairs, list)
    assert as_json["total"] == len(pairs)
    assert {pair["kind"] for pair in pairs} == {"artist", "label", "group", "release"}
    for side in (pair[name] for pair in pairs for name in ("first", "second")):
        assert ("name" in side) is not side["key"].startswith("discogs:")
        if side["key"].startswith("discogs:"):
            assert set(side) == {"key", "url"}
    confidences = [pair["confidence"] for pair in pairs]
    assert confidences == sorted(confidences, reverse=True)


@pytest.mark.usefixtures("database")
def test_review_filters_limits_and_prints_commands_that_work() -> None:
    assert "Nothing to review" in run("review")
    run("build")

    only = run_json("review", "--kind", "label", "--limit", "1")
    pairs = only["pairs"]
    assert isinstance(pairs, list)
    assert [pair["kind"] for pair in pairs] == ["label"]
    assert isinstance(only["total"], int)
    assert only["total"] > 1

    shown = run("review", "--kind", "label")
    assert "catalog link label 'spotify:northern lights' discogs:6" in shown
    assert f"{only['total']} of {only['total']} undecided" in shown
    run("link", "label", "spotify:northern lights", "discogs:6")
    assert "'spotify:northern lights' discogs:6" not in run("review", "--kind", "label")


def test_a_decision_is_idempotent_can_be_flipped_and_removed(database: str) -> None:
    said = run("link", "artist", "spotify:x", "discogs:5")
    assert "Recorded" in said
    assert "catalog build" in said
    row = ("artist", "discogs", "5", "spotify", "x")
    assert decisions(database) == [(*row, "confirm")]

    # Either order names the same pair.
    assert "Already recorded" in run("link", "artist", "discogs:5", "spotify:x")
    assert run_json("reject", "artist", "discogs:5", "spotify:x") == {
        "kind": "artist",
        "first": "discogs:5",
        "second": "spotify:x",
        "decision": "reject",
        "change": "changed",
    }
    assert decisions(database) == [(*row, "reject")]

    assert "Forgot" in run("undecide", "artist", "spotify:x", "discogs:5")
    assert decisions(database) == []
    assert "There is no decision" in run("undecide", "artist", "spotify:x", "discogs:5")


def test_names_may_be_typed_as_written(database: str) -> None:
    run("link", "label", "spotify:Northern Lights Records", "bandcamp:name:Other: Imprint")
    assert decisions(database) == [
        ("label", "bandcamp", "name:other imprint", "spotify", "northern lights", "confirm")
    ]
    run("undecide", "label", "bandcamp:name:Other: Imprint", "spotify:Northern Lights Records")
    assert decisions(database) == []


@pytest.mark.usefixtures("database")
@pytest.mark.parametrize(
    ("kind", "key"),
    [
        ("artist", "bandcamp:50:aurora"),
        ("artist", "bandcamp:50:guest"),
        ("artist", "bandcamp:51:The Solo"),
        ("label", "bandcamp:account:50"),
        ("label", "discogs:6"),
        ("group", "discogs:master:7"),
        ("group", "discogs:release:1"),
        ("group", "bandcamp:album:500"),
        ("release", "discogs:11"),
        ("release", "bandcamp:track:501"),
        ("release", "spotify:lake"),
    ],
)
def test_every_kind_of_key_is_found(kind: str, key: str) -> None:
    other = {"artist": "spotify:y", "label": "spotify:northern lights"}.get(kind, "spotify:box")
    run("reject", kind, key, other)


@pytest.mark.parametrize(
    ("arguments", "complaint"),
    [
        (("artist", "spotify:x", "77"), "is not a source key"),
        (("artist", "deezer:1", "spotify:x"), "is not a source key"),
        (("artist", "spotify:x", "discogs:master:5"), "is not a discogs artist key"),
        (("group", "spotify:lake", "discogs:1"), "master:ID"),
        (("artist", "spotify:x", "discogs:404"), "no artist 'discogs:404'"),
        (("artist", "spotify:nobody", "discogs:5"), "no artist 'spotify:nobody'"),
        (("artist", "bandcamp:50:nobody", "discogs:5"), "no artist 'bandcamp:50:nobody'"),
        (("label", "spotify:[/oops] label", "discogs:6"), "[/oops] label"),
        (("label", "bandcamp:account:51", "discogs:6"), "no label 'bandcamp:account:51'"),
        # It has a master, so its group is that of the master.
        (("group", "spotify:twice", "discogs:release:11"), "no group 'discogs:release:11'"),
        (("release", "spotify:twice", "bandcamp:track:500"), "no release 'bandcamp:track:500'"),
        (("artist", "spotify:x", "spotify:x"), "same entity"),
        (("label", "spotify:northern lights", "spotify:Northern Lights Ltd"), "same entity"),
    ],
)
def test_a_wrong_key_is_explained_and_nothing_is_stored(
    database: str, arguments: tuple[str, str, str], complaint: str
) -> None:
    for command in ("link", "reject"):
        output = " ".join(run(command, *arguments, code=1).split())
        assert complaint in output
    assert decisions(database) == []
