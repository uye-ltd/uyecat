"""The decorator that gives every task kind provenance for free."""

from uuid import uuid4

import pytest

from tests.app.fakes import (
    FakeCatalogRepository,
)
from uyecat.domain.models import (
    EntityLink,
    EntityType,
    TaskEntityRole,
)
from uyecat.domain.ports import (
    CatalogRepository,
)
from uyecat_tests.factories import (
    ALBUM_ID,
    ARTIST_ID,
    GUEST_ID,
    TRACK_ID,
    make_album,
    make_artist,
    make_artist_credit,
    make_link,
    make_raw_payload,
    make_track,
    sid,
)
from uyemanager.app.task_scope import (
    TaskScopedCatalogRepository,
)

TASK_ID = uuid4()


@pytest.fixture
def store() -> FakeCatalogRepository:
    return FakeCatalogRepository()


@pytest.fixture
def scoped(store: FakeCatalogRepository) -> TaskScopedCatalogRepository:
    return TaskScopedCatalogRepository(store, TASK_ID, store)


def linked(store: FakeCatalogRepository, entity_type: EntityType) -> set[int]:
    return {
        link.entity_id
        for link in store.entity_links.values()
        if link.entity_type is entity_type and link.task_id == TASK_ID
    }


def internal(store: FakeCatalogRepository, entity_type: EntityType, value: str) -> int:
    return store.internal_ids[(entity_type, value)]


def test_the_decorator_satisfies_the_repository_port(
    scoped: TaskScopedCatalogRepository,
) -> None:
    assert isinstance(scoped, CatalogRepository)


# --- writes that establish provenance --------------------------------------


async def test_artists_are_stored_and_linked(
    scoped: TaskScopedCatalogRepository, store: FakeCatalogRepository
) -> None:
    await scoped.upsert_artists([make_artist()])

    assert ARTIST_ID in store.artists
    assert linked(store, EntityType.artist) == {internal(store, EntityType.artist, ARTIST_ID)}


async def test_collaborator_placeholders_are_linked_too(
    scoped: TaskScopedCatalogRepository, store: FakeCatalogRepository
) -> None:
    await scoped.upsert_artist_credits([make_artist_credit(source_id=sid(GUEST_ID))])

    assert GUEST_ID in store.refs
    assert linked(store, EntityType.artist) == {internal(store, EntityType.artist, GUEST_ID)}


async def test_albums_are_stored_and_linked(
    scoped: TaskScopedCatalogRepository, store: FakeCatalogRepository
) -> None:
    await scoped.upsert_albums([make_album()])

    assert ALBUM_ID in store.albums
    assert linked(store, EntityType.album) == {internal(store, EntityType.album, ALBUM_ID)}


async def test_tracks_are_stored_and_linked(
    scoped: TaskScopedCatalogRepository, store: FakeCatalogRepository
) -> None:
    await scoped.upsert_tracks([make_track()])

    assert TRACK_ID in store.tracks
    assert linked(store, EntityType.track) == {internal(store, EntityType.track, TRACK_ID)}


async def test_each_entity_kind_gets_its_own_type(
    scoped: TaskScopedCatalogRepository, store: FakeCatalogRepository
) -> None:
    await scoped.upsert_artists([make_artist()])
    await scoped.upsert_albums([make_album()])
    await scoped.upsert_tracks([make_track()])

    assert {link.entity_type for link in store.entity_links.values()} == {
        EntityType.artist,
        EntityType.album,
        EntityType.track,
    }


async def test_empty_input_records_nothing(
    scoped: TaskScopedCatalogRepository, store: FakeCatalogRepository
) -> None:
    await scoped.upsert_artists([])
    await scoped.upsert_albums([])
    await scoped.upsert_tracks([])
    await scoped.upsert_artist_credits([])

    assert store.entity_links == {}


async def test_two_decorators_over_one_store_accumulate(
    store: FakeCatalogRepository,
) -> None:
    other_task = uuid4()

    await TaskScopedCatalogRepository(store, TASK_ID, store).upsert_artists([make_artist()])
    await TaskScopedCatalogRepository(store, other_task, store).upsert_artists([make_artist()])

    assert {link.task_id for link in store.entity_links.values()} == {TASK_ID, other_task}


# --- everything else is pass-through ---------------------------------------


async def test_edges_and_payloads_are_not_linked(
    scoped: TaskScopedCatalogRepository, store: FakeCatalogRepository
) -> None:
    await scoped.upsert_artist_album_links([make_link()])
    await store.upsert_raw_payloads([make_raw_payload()])

    assert store.links
    assert store.raw
    assert store.entity_links == {}


async def test_the_double_never_demotes_a_role_either(store: FakeCatalogRepository) -> None:
    seen: list[str] = []
    for role in ("discovered", "member", "discovered", "target", "member", "discovered"):
        link = EntityLink(source_id=sid(ARTIST_ID), role=TaskEntityRole(role))
        await store.link_entities(TASK_ID, EntityType.artist, [link])
        seen.extend(link.role.value for link in store.entity_links.values())

    assert seen == ["discovered", "member", "member", "target", "target", "target"]
