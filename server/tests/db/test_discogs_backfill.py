"""Offline replay of stored Discogs responses through the current mappers."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from uyecat.app.stop import (
    StopController,
    StopReason,
)
from uyecat.domain.discogs import (
    DiscogsArtist,
    DiscogsEntityType,
    DiscogsLabel,
    DiscogsRawPayload,
    DiscogsRelease,
)
from uyecat.infra.discogs.gateway import (
    DiscogsPayloadReader,
)
from uyecat_tests.helpers import FIXTURES as RECORDED
from uyemanager.app.backfill import (
    BackfillReport,
    DiscogsBackfillUseCase,
)
from uyemanager.infra.db.discogs.models import (
    DiscogsArtistRow,
    DiscogsLabelRow,
    DiscogsRawPayloadRow,
    DiscogsReleaseRow,
    DiscogsReleaseTrackRow,
    DiscogsTaskEntityRow,
)
from uyemanager.infra.db.discogs.uow import (
    SqlAlchemyDiscogsUnitOfWork,
)
from uyemanager.infra.db.models import (
    TaskRow,
)

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

FIXTURES = RECORDED / "discogs"
RELEASE = 4950798
FETCHED = datetime(2026, 1, 1, tzinfo=UTC)
LATER = FETCHED + timedelta(days=1)


def load(name: str) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads((FIXTURES / f"{name}.json").read_text())
    return loaded


def raw(
    entity_type: DiscogsEntityType, payload: dict[str, Any], entity_id: int | None = None
) -> DiscogsRawPayload:
    entity_id = entity_id or payload["id"]
    path = f"/{entity_type.value}s/{entity_id}"
    return DiscogsRawPayload(entity_type, entity_id, path, payload, FETCHED)


async def seed(factory: async_sessionmaker[AsyncSession], *payloads: DiscogsRawPayload) -> None:
    """Store rows as an older mapper might have left them, and the responses they came from."""
    async with SqlAlchemyDiscogsUnitOfWork(factory) as uow:
        await uow.discogs.upsert_release(
            DiscogsRelease(id=RELEASE, title="Old title", fetched_at=FETCHED)
        )
        await uow.discogs.upsert_raw_payloads(
            payloads or [raw(DiscogsEntityType.release, load("release"))]
        )
        await uow.commit()


async def backfill(
    factory: async_sessionmaker[AsyncSession],
    *,
    dry_run: bool = False,
    reader: DiscogsPayloadReader | None = None,
    stop: StopController | None = None,
    batch_size: int = 100,
) -> BackfillReport:
    return await DiscogsBackfillUseCase(
        lambda task_id=None: SqlAlchemyDiscogsUnitOfWork(factory, task_id=task_id),
        reader or DiscogsPayloadReader(),
        stop=stop,
        batch_size=batch_size,
    ).execute(dry_run=dry_run)


async def release_row(factory: async_sessionmaker[AsyncSession]) -> DiscogsReleaseRow:
    async with factory() as session:
        row = await session.get(DiscogsReleaseRow, RELEASE)
    assert row is not None
    return row


async def count(factory: async_sessionmaker[AsyncSession], model: type[Any]) -> int:
    async with factory() as session:
        return await session.scalar(select(func.count()).select_from(model)) or 0


async def test_backfill_restores_columns_and_child_rows(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await seed(session_factory)
    assert (await backfill(session_factory)).counters == {"releases": 1}
    async with session_factory() as session:
        await session.execute(update(DiscogsReleaseRow).values(country=""))
        await session.execute(delete(DiscogsReleaseTrackRow))
        await session.commit()

    report = await backfill(session_factory)

    assert (report.payloads_read, report.payloads_skipped) == (1, 0)
    row = await release_row(session_factory)
    assert (row.country, row.fetched_at) == (load("release")["country"], FETCHED)
    assert await count(session_factory, DiscogsReleaseTrackRow) > 0
    assert await count(session_factory, TaskRow) == 0
    assert await count(session_factory, DiscogsTaskEntityRow) == 0


async def test_backfill_replays_artists_and_labels(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    artist, label = load("artist"), load("label")
    await seed(
        session_factory,
        raw(DiscogsEntityType.artist, artist),
        raw(DiscogsEntityType.label, label),
    )

    report = await backfill(session_factory)

    assert report.counters == {"artists": 1, "labels": 1}
    async with session_factory() as session:
        stored_artist = await session.get(DiscogsArtistRow, artist["id"])
        stored_label = await session.get(DiscogsLabelRow, label["id"])
    assert stored_artist is not None
    assert stored_label is not None
    assert (stored_artist.name, stored_artist.fetched_at) == (artist["name"], FETCHED)
    assert (stored_label.name, stored_label.fetched_at) == (label["name"], FETCHED)


async def test_backfill_leaves_a_gone_release_gone(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await seed(session_factory)
    async with SqlAlchemyDiscogsUnitOfWork(session_factory) as uow:
        await uow.discogs.mark_gone(DiscogsEntityType.release, RELEASE)
        await uow.commit()
    gone_at = (await release_row(session_factory)).gone_at

    await backfill(session_factory)

    row = await release_row(session_factory)
    assert row.title != "Old title"
    assert (row.gone_at, row.fetched_at) == (gone_at, FETCHED)


async def test_backfill_skips_a_row_fetched_after_its_response(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await seed(session_factory)
    async with SqlAlchemyDiscogsUnitOfWork(session_factory) as uow:
        await uow.discogs.upsert_release(
            DiscogsRelease(id=RELEASE, title="Newer title", fetched_at=LATER)
        )
        await uow.commit()

    report = await backfill(session_factory)

    assert (report.payloads_skipped, report.counters) == (1, {})
    assert (await release_row(session_factory)).title == "Newer title"


async def test_backfill_does_not_overwrite_a_fetched_reference(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    credited = load("release")["artists"][0]["id"]
    await seed(session_factory)
    async with SqlAlchemyDiscogsUnitOfWork(session_factory) as uow:
        await uow.discogs.upsert_artists(
            [DiscogsArtist(id=credited, name="Fetched name", fetched_at=LATER)]
        )
        await uow.discogs.upsert_labels([DiscogsLabel(id=1, name="Unrelated")])
        await uow.commit()

    await backfill(session_factory)

    async with session_factory() as session:
        row = await session.get(DiscogsArtistRow, credited)
    assert row is not None
    assert (row.name, row.fetched_at) == ("Fetched name", LATER)


@pytest.mark.parametrize(
    "broken",
    [
        {"title": "no id"},
        {"id": RELEASE + 1, "title": "another entity's response"},
    ],
)
async def test_backfill_skips_an_unreadable_response_and_goes_on(
    session_factory: async_sessionmaker[AsyncSession], broken: dict[str, Any]
) -> None:
    await seed(
        session_factory,
        raw(DiscogsEntityType.release, broken, entity_id=1),
        raw(DiscogsEntityType.release, load("release")),
    )

    report = await backfill(session_factory, batch_size=1)

    assert (report.payloads_read, report.payloads_skipped) == (2, 1)
    assert report.counters == {"releases": 1}
    assert (await release_row(session_factory)).title != "Old title"


async def test_backfill_stops_between_pages(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await seed(
        session_factory,
        raw(DiscogsEntityType.release, load("release")),
        raw(DiscogsEntityType.artist, load("artist")),
    )
    stop = StopController()

    class Interrupted(DiscogsPayloadReader):
        def decode(
            self, payload: DiscogsRawPayload
        ) -> DiscogsArtist | DiscogsLabel | DiscogsRelease | None:
            stop.request(StopReason.interrupted)
            return super().decode(payload)

    report = await backfill(session_factory, reader=Interrupted(), stop=stop, batch_size=1)

    assert report.stop_reason is StopReason.interrupted
    assert (report.payloads_read, report.counters) == (1, {"releases": 1})
    assert (await release_row(session_factory)).title != "Old title"  # the page was finished
    async with session_factory() as session:
        artist = await session.get(DiscogsArtistRow, load("artist")["id"])
    assert artist is None or artist.is_stub  # the second page was left unread


async def test_backfill_dry_run_writes_nothing(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await seed(session_factory)

    report = await backfill(session_factory, dry_run=True)

    assert (report.dry_run, report.counters) == (True, {"releases": 1})
    assert (await release_row(session_factory)).title == "Old title"
    assert await count(session_factory, DiscogsArtistRow) == 0
    assert await count(session_factory, DiscogsRawPayloadRow) == 1
