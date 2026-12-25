"""Provenance links against a real database: they accumulate and are never overwritten."""

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from uyecat.domain.models import (
    EntityLink,
    EntityType,
    TaskEntityRole,
)
from uyecat_tests.factories import (
    ALBUM_ID,
    ARTIST_ID,
    make_album,
    make_artist,
    make_artist_credit,
    make_task,
    make_track,
    sid,
)
from uyemanager.infra.db.models import (
    TaskEntityRow,
    TaskRow,
)
from uyemanager.infra.db.repository_set import (
    SqlAlchemyRepositories,
)

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]


def links(*values: str, role: TaskEntityRole = TaskEntityRole.discovered) -> list[EntityLink]:
    """Shorthand for the provenance links a test wants to write."""
    return [EntityLink(source_id=sid(value), role=role) for value in values]


async def link_rows(session: AsyncSession) -> list[TaskEntityRow]:
    stmt = select(TaskEntityRow).order_by(TaskEntityRow.entity_type, TaskEntityRow.entity_id)
    return list((await session.execute(stmt)).scalars().all())


async def test_a_link_records_both_timestamps(
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:
    task = make_task()
    await repository.tasks.save_task(task)

    await repository.provenance.link_entities(task.id, EntityType.artist, links(ARTIST_ID))

    rows = await link_rows(session)
    assert len(rows) == 1
    assert rows[0].task_id == task.id
    assert rows[0].entity_type is EntityType.artist
    assert rows[0].first_seen_at == rows[0].last_seen_at


async def test_two_tasks_over_the_same_entity_keep_both_links(
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:
    first, second = make_task(), make_task()
    await repository.tasks.save_task(first)
    await repository.tasks.save_task(second)

    await repository.provenance.link_entities(first.id, EntityType.artist, links(ARTIST_ID))
    await repository.provenance.link_entities(second.id, EntityType.artist, links(ARTIST_ID))

    rows = await link_rows(session)
    assert {row.task_id for row in rows} == {first.id, second.id}


async def test_relinking_within_a_task_preserves_first_seen_at(
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:
    task = make_task()
    await repository.tasks.save_task(task)
    await repository.provenance.link_entities(task.id, EntityType.artist, links(ARTIST_ID))
    original = (await link_rows(session))[0].first_seen_at

    await repository.provenance.link_entities(task.id, EntityType.artist, links(ARTIST_ID))

    session.expire_all()
    row = (await link_rows(session))[0]
    assert row.first_seen_at == original
    assert row.last_seen_at >= original


async def test_the_same_id_under_different_types_is_two_links(
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:
    task = make_task()
    await repository.tasks.save_task(task)

    await repository.provenance.link_entities(task.id, EntityType.artist, links("shared-id"))
    await repository.provenance.link_entities(task.id, EntityType.album, links("shared-id"))

    assert len(await link_rows(session)) == 2


async def test_duplicates_inside_one_call_are_collapsed(
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:
    task = make_task()
    await repository.tasks.save_task(task)

    await repository.provenance.link_entities(
        task.id,
        EntityType.track,
        links("t1", "t1", "t2"),
    )

    assert len(await link_rows(session)) == 2


async def test_linking_nothing_is_a_no_op(
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:
    task = make_task()
    await repository.tasks.save_task(task)

    await repository.provenance.link_entities(task.id, EntityType.artist, [])

    assert await link_rows(session) == []


async def test_a_link_requires_an_existing_task(
    repository: SqlAlchemyRepositories,
) -> None:
    with pytest.raises(IntegrityError):
        await repository.provenance.link_entities(
            make_task().id, EntityType.artist, links(ARTIST_ID)
        )


async def test_upserting_an_entity_never_touches_its_links(
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:
    task = make_task()
    await repository.tasks.save_task(task)
    await repository.catalog.upsert_artists([make_artist()])
    await repository.catalog.upsert_albums([make_album()])
    await repository.provenance.link_entities(task.id, EntityType.artist, links(ARTIST_ID))
    await repository.provenance.link_entities(task.id, EntityType.album, links(ALBUM_ID))
    before = len(await link_rows(session))

    # Re-upserting replaces child collections; provenance must be untouched.
    await repository.catalog.upsert_artists([make_artist(name="Renamed", genres=(), images=())])
    await repository.catalog.upsert_albums([make_album(name="Renamed", copyrights=(), images=())])
    await repository.catalog.upsert_artist_credits([make_artist_credit(source_id=sid(ARTIST_ID))])

    assert len(await link_rows(session)) == before


async def test_deleting_a_task_cascades_to_its_links_only(
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:
    first, second = make_task(), make_task()
    await repository.tasks.save_task(first)
    await repository.tasks.save_task(second)
    await repository.provenance.link_entities(first.id, EntityType.artist, links(ARTIST_ID))
    await repository.provenance.link_entities(second.id, EntityType.artist, links(ARTIST_ID))

    await session.execute(delete(TaskRow).where(TaskRow.id == first.id))

    rows = await link_rows(session)
    assert [row.task_id for row in rows] == [second.id]


async def test_entity_counts_are_grouped_by_type(
    repository: SqlAlchemyRepositories,
) -> None:
    task = make_task()
    await repository.tasks.save_task(task)
    await repository.provenance.link_entities(task.id, EntityType.artist, links("a1", "a2"))
    await repository.provenance.link_entities(task.id, EntityType.track, links("t1"))

    assert await repository.provenance.task_entity_counts(task.id) == {"artist": 2, "track": 1}


async def test_entity_counts_of_an_untouched_task_are_empty(
    repository: SqlAlchemyRepositories,
) -> None:
    task = make_task()
    await repository.tasks.save_task(task)

    assert await repository.provenance.task_entity_counts(task.id) == {}


async def test_reverse_lookup_lists_tasks_newest_first(
    repository: SqlAlchemyRepositories,
) -> None:
    older = make_task()
    newer = make_task()
    newer.started_at = older.started_at.replace(year=older.started_at.year + 1)
    await repository.tasks.save_task(older)
    await repository.tasks.save_task(newer)
    await repository.provenance.link_entities(older.id, EntityType.artist, links(ARTIST_ID))
    await repository.provenance.link_entities(newer.id, EntityType.artist, links(ARTIST_ID))

    found = await repository.provenance.tasks_for_entity(EntityType.artist, sid(ARTIST_ID))

    assert [task.id for task in found] == [newer.id, older.id]


async def test_reverse_lookup_of_an_unknown_entity_is_empty(
    repository: SqlAlchemyRepositories,
) -> None:
    assert await repository.provenance.tasks_for_entity(EntityType.artist, sid("nobody")) == []


async def test_links_are_counted_in_table_counts(
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:
    task = make_task()
    await repository.tasks.save_task(task)
    await repository.provenance.link_entities(task.id, EntityType.artist, links("a1", "a2"))

    counts = await repository.queries.table_counts()

    assert counts["task_entities"] == 2
    assert counts["tasks"] == 1
    assert (
        await session.execute(select(func.count()).select_from(TaskEntityRow))
    ).scalar_one() == 2


async def test_a_stored_album_is_linked_with_everything_on_it(
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:
    writer, skipper = make_task(), make_task()
    for task in (writer, skipper):
        await repository.tasks.save_task(task)
    other = "another-album"
    await repository.catalog.upsert_albums([make_album(), make_album(source_id=sid(other))])
    guest = make_artist_credit(source_id=sid("guest"))
    await repository.catalog.upsert_tracks(
        [make_track(artists=(guest,)), make_track(source_id=sid("t2"), album_source_id=sid(other))]
    )
    await repository.provenance.link_entities(
        skipper.id, EntityType.album, links(ALBUM_ID, role=TaskEntityRole.member)
    )

    await repository.provenance.link_stored_albums(skipper.id, [sid(ALBUM_ID)])
    await repository.provenance.link_stored_albums(skipper.id, [sid(ALBUM_ID)])

    assert await repository.provenance.task_entity_counts(skipper.id) == {
        "album": 1,
        "track": 1,
        "artist": 2,
    }
    album = next(row for row in await link_rows(session) if row.entity_type is EntityType.album)
    assert album.role is TaskEntityRole.member  # not demoted
    assert await repository.provenance.task_entity_counts(writer.id) == {}


async def test_a_stored_album_is_linked_with_a_track_another_album_was_written_with_later(
    repository: SqlAlchemyRepositories,
) -> None:
    task = make_task()
    await repository.tasks.save_task(task)
    guest = make_artist_credit(source_id=sid("guest"))
    for album in (ALBUM_ID, "another-album"):
        await repository.catalog.upsert_albums([make_album(source_id=sid(album))])
        await repository.catalog.upsert_tracks(
            [make_track(album_source_id=sid(album), artists=(guest,))]
        )

    await repository.provenance.link_stored_albums(task.id, [sid(ALBUM_ID)])

    assert await repository.provenance.task_entity_counts(task.id) == {
        "album": 1,
        "track": 1,
        "artist": 2,
    }


async def test_a_role_only_ever_gets_more_specific(
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:
    task = make_task()
    await repository.tasks.save_task(task)

    seen = []
    for role in ("discovered", "member", "discovered", "target", "member", "discovered"):
        await repository.provenance.link_entities(
            task.id, EntityType.artist, links(ARTIST_ID, role=TaskEntityRole(role))
        )
        session.expire_all()
        seen.append((await link_rows(session))[0].role.value)

    assert seen == ["discovered", "member", "member", "target", "target", "target"]
