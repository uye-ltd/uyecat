"""Provenance links against a real database: they accumulate and are never overwritten."""

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from spotify_scraper.domain.models import EntityLink, EntityType, TaskEntityRole
from spotify_scraper.infrastructure.db.models import TaskEntityRow, TaskRow
from spotify_scraper.infrastructure.db.repositories import SqlAlchemyCatalogRepository
from tests.db.factories import (
    ALBUM_ID,
    ARTIST_ID,
    make_album,
    make_artist,
    make_artist_credit,
    make_task,
    sid,
)

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]


def links(*values: str, role: TaskEntityRole = TaskEntityRole.discovered) -> list[EntityLink]:
    """Shorthand for the provenance links a test wants to write."""
    return [EntityLink(source_id=sid(value), role=role) for value in values]


async def link_rows(session: AsyncSession) -> list[TaskEntityRow]:
    stmt = select(TaskEntityRow).order_by(TaskEntityRow.entity_type, TaskEntityRow.entity_id)
    return list((await session.execute(stmt)).scalars().all())


async def test_a_link_records_both_timestamps(
    repository: SqlAlchemyCatalogRepository, session: AsyncSession
) -> None:
    task = make_task()
    await repository.save_task(task)

    await repository.link_entities(task.id, EntityType.artist, links(ARTIST_ID))

    rows = await link_rows(session)
    assert len(rows) == 1
    assert rows[0].task_id == task.id
    assert rows[0].entity_type is EntityType.artist
    assert rows[0].first_seen_at == rows[0].last_seen_at


async def test_two_tasks_over_the_same_entity_keep_both_links(
    repository: SqlAlchemyCatalogRepository, session: AsyncSession
) -> None:
    first, second = make_task(), make_task()
    await repository.save_task(first)
    await repository.save_task(second)

    await repository.link_entities(first.id, EntityType.artist, links(ARTIST_ID))
    await repository.link_entities(second.id, EntityType.artist, links(ARTIST_ID))

    rows = await link_rows(session)
    assert {row.task_id for row in rows} == {first.id, second.id}


async def test_relinking_within_a_task_preserves_first_seen_at(
    repository: SqlAlchemyCatalogRepository, session: AsyncSession
) -> None:
    task = make_task()
    await repository.save_task(task)
    await repository.link_entities(task.id, EntityType.artist, links(ARTIST_ID))
    original = (await link_rows(session))[0].first_seen_at

    await repository.link_entities(task.id, EntityType.artist, links(ARTIST_ID))

    session.expire_all()
    row = (await link_rows(session))[0]
    assert row.first_seen_at == original
    assert row.last_seen_at >= original


async def test_the_same_id_under_different_types_is_two_links(
    repository: SqlAlchemyCatalogRepository, session: AsyncSession
) -> None:
    task = make_task()
    await repository.save_task(task)

    await repository.link_entities(task.id, EntityType.artist, links("shared-id"))
    await repository.link_entities(task.id, EntityType.album, links("shared-id"))

    assert len(await link_rows(session)) == 2


async def test_duplicates_inside_one_call_are_collapsed(
    repository: SqlAlchemyCatalogRepository, session: AsyncSession
) -> None:
    task = make_task()
    await repository.save_task(task)

    await repository.link_entities(
        task.id,
        EntityType.track,
        links("t1", "t1", "t2"),
    )

    assert len(await link_rows(session)) == 2


async def test_linking_nothing_is_a_no_op(
    repository: SqlAlchemyCatalogRepository, session: AsyncSession
) -> None:
    task = make_task()
    await repository.save_task(task)

    await repository.link_entities(task.id, EntityType.artist, [])

    assert await link_rows(session) == []


async def test_a_link_requires_an_existing_task(
    repository: SqlAlchemyCatalogRepository,
) -> None:
    with pytest.raises(IntegrityError):
        await repository.link_entities(make_task().id, EntityType.artist, links(ARTIST_ID))


async def test_upserting_an_entity_never_touches_its_links(
    repository: SqlAlchemyCatalogRepository, session: AsyncSession
) -> None:
    task = make_task()
    await repository.save_task(task)
    await repository.upsert_artists([make_artist()])
    await repository.upsert_albums([make_album()])
    await repository.link_entities(task.id, EntityType.artist, links(ARTIST_ID))
    await repository.link_entities(task.id, EntityType.album, links(ALBUM_ID))
    before = len(await link_rows(session))

    # Re-upserting replaces child collections; provenance must be untouched.
    await repository.upsert_artists([make_artist(name="Renamed", genres=(), images=())])
    await repository.upsert_albums([make_album(name="Renamed", copyrights=(), images=())])
    await repository.upsert_artist_credits([make_artist_credit(source_id=sid(ARTIST_ID))])

    assert len(await link_rows(session)) == before


async def test_deleting_a_task_cascades_to_its_links_only(
    repository: SqlAlchemyCatalogRepository, session: AsyncSession
) -> None:
    first, second = make_task(), make_task()
    await repository.save_task(first)
    await repository.save_task(second)
    await repository.link_entities(first.id, EntityType.artist, links(ARTIST_ID))
    await repository.link_entities(second.id, EntityType.artist, links(ARTIST_ID))

    await session.execute(delete(TaskRow).where(TaskRow.id == first.id))

    rows = await link_rows(session)
    assert [row.task_id for row in rows] == [second.id]


async def test_entity_counts_are_grouped_by_type(
    repository: SqlAlchemyCatalogRepository,
) -> None:
    task = make_task()
    await repository.save_task(task)
    await repository.link_entities(task.id, EntityType.artist, links("a1", "a2"))
    await repository.link_entities(task.id, EntityType.track, links("t1"))

    assert await repository.task_entity_counts(task.id) == {"artist": 2, "track": 1}


async def test_entity_counts_of_an_untouched_task_are_empty(
    repository: SqlAlchemyCatalogRepository,
) -> None:
    task = make_task()
    await repository.save_task(task)

    assert await repository.task_entity_counts(task.id) == {}


async def test_reverse_lookup_lists_tasks_newest_first(
    repository: SqlAlchemyCatalogRepository,
) -> None:
    older = make_task()
    newer = make_task()
    newer.started_at = older.started_at.replace(year=older.started_at.year + 1)
    await repository.save_task(older)
    await repository.save_task(newer)
    await repository.link_entities(older.id, EntityType.artist, links(ARTIST_ID))
    await repository.link_entities(newer.id, EntityType.artist, links(ARTIST_ID))

    found = await repository.tasks_for_entity(EntityType.artist, sid(ARTIST_ID))

    assert [task.id for task in found] == [newer.id, older.id]


async def test_reverse_lookup_of_an_unknown_entity_is_empty(
    repository: SqlAlchemyCatalogRepository,
) -> None:
    assert await repository.tasks_for_entity(EntityType.artist, sid("nobody")) == []


async def test_links_are_counted_in_table_counts(
    repository: SqlAlchemyCatalogRepository, session: AsyncSession
) -> None:
    task = make_task()
    await repository.save_task(task)
    await repository.link_entities(task.id, EntityType.artist, links("a1", "a2"))

    counts = await repository.table_counts()

    assert counts["task_entities"] == 2
    assert counts["tasks"] == 1
    assert (
        await session.execute(select(func.count()).select_from(TaskEntityRow))
    ).scalar_one() == 2
