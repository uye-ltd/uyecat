from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from spotify_scraper.domain.models import (
    Album,
    AlbumGroup,
    AlbumType,
    DeepScope,
    EntityLink,
    EntityType,
    ExternalIds,
    Image,
    RateLimit,
    TaskEntityRole,
    TaskKind,
    TaskStatus,
)
from spotify_scraper.infrastructure.db.models import (
    AlbumArtistRow,
    AlbumCopyrightRow,
    AlbumExternalIdRow,
    AlbumImageRow,
    AlbumMarketRow,
    AlbumRow,
    ArtistGenreRow,
    ArtistImageRow,
    ArtistRow,
    GenreRow,
    PlaylistRow,
    TrackArtistRow,
    TrackRow,
)
from spotify_scraper.infrastructure.db.repositories import SqlAlchemyCatalogRepository
from tests.db.factories import (
    ALBUM_ID,
    ARTIST_ID,
    GUEST_ID,
    PLAYLIST_ID,
    make_album,
    make_artist,
    make_artist_credit,
    make_link,
    make_playlist,
    make_playlist_track,
    make_raw_payload,
    make_task,
    make_track,
    sid,
)

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

MARKED_AT = datetime(2026, 9, 20, tzinfo=UTC)
# Far enough ahead that everything counts as stale, so selection tests isolate selection.
ALWAYS_STALE = datetime(2099, 1, 1, tzinfo=UTC)


async def count(session: AsyncSession, model: type[object]) -> int:
    return (await session.execute(select(func.count()).select_from(model))).scalar_one()


async def seed_album(repository: SqlAlchemyCatalogRepository) -> None:
    await repository.upsert_artists([make_artist()])
    await repository.upsert_albums([make_album()])
    await repository.upsert_artist_album_links([make_link()])


# --- artists ---------------------------------------------------------------


async def test_artist_round_trips_with_genres_and_images(
    repository: SqlAlchemyCatalogRepository,
) -> None:
    await repository.upsert_artists([make_artist()])

    stored = await repository.get_artist(sid(ARTIST_ID))

    assert stored is not None
    assert stored.name == "Radiohead"
    assert stored.popularity == 79
    assert stored.followers_total == 9123456
    assert stored.genres == ("alternative rock", "art rock")
    assert stored.images == (Image(url="https://i.scdn.co/image/large", width=640, height=640),)


async def test_unknown_artist_reads_as_none(repository: SqlAlchemyCatalogRepository) -> None:
    assert await repository.get_artist(sid("missing")) is None


async def test_re_upserting_an_artist_updates_instead_of_duplicating(
    repository: SqlAlchemyCatalogRepository, session: AsyncSession
) -> None:
    await repository.upsert_artists([make_artist()])
    await repository.upsert_artists([make_artist(name="Radiohead (remastered)", popularity=80)])

    stored = await repository.get_artist(sid(ARTIST_ID))
    assert stored is not None
    assert stored.name == "Radiohead (remastered)"
    assert stored.popularity == 80
    assert (await repository.table_counts())["artists"] == 1
    assert await count(session, ArtistImageRow) == 1


async def test_shrinking_a_collection_removes_the_stale_rows(
    repository: SqlAlchemyCatalogRepository, session: AsyncSession
) -> None:
    await repository.upsert_artists([make_artist()])
    await repository.upsert_artists([make_artist(genres=(), images=())])

    assert await count(session, ArtistGenreRow) == 0
    assert await count(session, ArtistImageRow) == 0


async def test_genres_are_shared_between_artists(
    repository: SqlAlchemyCatalogRepository, session: AsyncSession
) -> None:
    await repository.upsert_artists(
        [
            make_artist(genres=("art rock",)),
            make_artist(source_id=sid("other"), name="Other", genres=("art rock", "ambient")),
        ]
    )

    assert await count(session, GenreRow) == 2


async def test_collaborator_placeholders_are_inserted(
    repository: SqlAlchemyCatalogRepository,
) -> None:
    await repository.upsert_artist_credits([make_artist_credit()])

    stored = await repository.get_artist(sid(GUEST_ID))
    assert stored is not None
    assert stored.name == "Guest Player"


async def test_a_placeholder_never_downgrades_a_scraped_artist(
    repository: SqlAlchemyCatalogRepository,
) -> None:
    await repository.upsert_artists([make_artist()])
    await repository.upsert_artist_credits(
        [make_artist_credit(source_id=sid(ARTIST_ID), name="stale")]
    )

    stored = await repository.get_artist(sid(ARTIST_ID))
    assert stored is not None
    assert stored.name == "Radiohead"
    assert stored.popularity == 79


async def test_duplicate_placeholders_in_one_call_are_collapsed(
    repository: SqlAlchemyCatalogRepository,
) -> None:
    await repository.upsert_artist_credits(
        [make_artist_credit(), make_artist_credit(name="Renamed")]
    )

    assert (await repository.table_counts())["artists"] == 1


async def test_find_artists_by_name_matches_case_insensitively(
    repository: SqlAlchemyCatalogRepository,
) -> None:
    await repository.upsert_artists([make_artist()])

    found = await repository.find_artists_by_name("radio", limit=5)
    assert [a.source_id.value for a in found] == [ARTIST_ID]
    assert await repository.find_artists_by_name("nobody", limit=5) == []


async def test_find_artists_prefers_fully_scraped_rows(
    repository: SqlAlchemyCatalogRepository,
) -> None:
    await repository.upsert_artist_credits(
        [make_artist_credit(source_id=sid("stub-1"), name="Radio Stub")]
    )
    await repository.upsert_artists([make_artist(name="Radio Full")])

    matches = await repository.find_artists_by_name("Radio", limit=5)

    assert matches[0].source_id.value == ARTIST_ID


# --- albums ----------------------------------------------------------------


async def test_album_children_are_persisted(
    repository: SqlAlchemyCatalogRepository, session: AsyncSession
) -> None:
    await repository.upsert_artists([make_artist()])
    await repository.upsert_albums([make_album()])

    assert await count(session, AlbumImageRow) == 1
    assert await count(session, AlbumCopyrightRow) == 1
    assert await count(session, AlbumMarketRow) == 2


async def test_album_credits_mint_the_artist_identity(
    repository: SqlAlchemyCatalogRepository, session: AsyncSession
) -> None:
    """Resolving credits creates the artist row, so a credit can never dangle."""
    await repository.upsert_albums([make_album()])

    assert await count(session, ArtistRow) == 1
    assert await count(session, AlbumArtistRow) == 1
    stored = await repository.get_artist(sid(ARTIST_ID))
    assert stored is not None
    assert stored.is_stub is True


async def test_artist_album_links_carry_the_group(
    repository: SqlAlchemyCatalogRepository,
) -> None:
    await seed_album(repository)

    artist = await repository.get_artist(sid(ARTIST_ID))
    assert artist is not None
    assert artist.id is not None
    links = await repository.artist_album_links(artist.id)

    assert [(link.album_source_id.value, link.album_group) for link in links] == [
        (ALBUM_ID, AlbumGroup.album)
    ]


async def test_an_album_group_change_is_applied_in_place(
    repository: SqlAlchemyCatalogRepository,
) -> None:
    await seed_album(repository)
    await repository.upsert_artist_album_links([make_link(album_group=AlbumGroup.compilation)])

    artist = await repository.get_artist(sid(ARTIST_ID))
    assert artist is not None
    assert artist.id is not None
    links = await repository.artist_album_links(artist.id)

    assert len(links) == 1
    assert links[0].album_group is AlbumGroup.compilation


# --- tracks ----------------------------------------------------------------


async def test_tracks_and_their_credits_are_persisted(
    repository: SqlAlchemyCatalogRepository, session: AsyncSession
) -> None:
    await seed_album(repository)
    await repository.upsert_tracks([make_track()])

    assert await count(session, TrackRow) == 1
    assert await count(session, TrackArtistRow) == 1


async def test_re_upserting_tracks_is_idempotent(
    repository: SqlAlchemyCatalogRepository, session: AsyncSession
) -> None:
    await seed_album(repository)
    await repository.upsert_tracks([make_track()])
    await repository.upsert_tracks([make_track(name="Airbag (remaster)")])

    assert await count(session, TrackRow) == 1
    assert await count(session, TrackArtistRow) == 1
    row = (await session.execute(select(TrackRow))).scalars().one()
    assert row.name == "Airbag (remaster)"
    assert row.isrc == "GBAYE9700001"


async def test_deleting_an_album_cascades_to_its_tracks(
    repository: SqlAlchemyCatalogRepository, session: AsyncSession
) -> None:
    await seed_album(repository)
    await repository.upsert_tracks([make_track()])

    album_pk = (
        await session.execute(
            select(AlbumExternalIdRow.album_id).where(AlbumExternalIdRow.external_id == ALBUM_ID)
        )
    ).scalar_one()
    await session.execute(delete(AlbumRow).where(AlbumRow.id == album_pk))

    assert await count(session, TrackRow) == 0


async def test_release_summary_reports_stored_track_counts(
    repository: SqlAlchemyCatalogRepository,
) -> None:
    await seed_album(repository)
    await repository.upsert_tracks([make_track()])

    artist = await repository.get_artist(sid(ARTIST_ID))
    assert artist is not None
    assert artist.id is not None
    releases = await repository.artist_releases(artist.id)

    assert len(releases) == 1
    assert releases[0].name == "OK Computer"
    assert releases[0].total_tracks == 12
    assert releases[0].tracks_stored == 1
    assert releases[0].album_group is AlbumGroup.album


async def test_release_summary_handles_albums_without_tracks(
    repository: SqlAlchemyCatalogRepository,
) -> None:
    await seed_album(repository)

    artist = await repository.get_artist(sid(ARTIST_ID))
    assert artist is not None
    assert artist.id is not None
    assert (await repository.artist_releases(artist.id))[0].tracks_stored == 0


# --- raw payloads and runs -------------------------------------------------


async def test_raw_payloads_are_replaced_on_refetch(
    repository: SqlAlchemyCatalogRepository,
) -> None:
    await repository.upsert_raw_payloads([make_raw_payload()])
    await repository.upsert_raw_payloads([make_raw_payload(payload={"id": ARTIST_ID, "v": 2})])

    assert (await repository.table_counts())["raw_payloads"] == 1


async def test_the_same_entity_can_have_payloads_from_several_endpoints(
    repository: SqlAlchemyCatalogRepository,
) -> None:
    await repository.upsert_raw_payloads([make_raw_payload(), make_raw_payload(endpoint="/search")])

    assert (await repository.table_counts())["raw_payloads"] == 2


async def test_tasks_are_updated_in_place_and_listed_newest_first(
    repository: SqlAlchemyCatalogRepository,
) -> None:
    task = make_task()
    await repository.save_task(task)
    task.status = TaskStatus.succeeded
    task.counters = {"albums": 3, "tracks": 40}
    await repository.save_task(task)

    tasks = await repository.recent_tasks(5)

    assert len(tasks) == 1
    assert tasks[0].status is TaskStatus.succeeded
    assert tasks[0].counters == {"albums": 3, "tracks": 40}
    assert tasks[0].kind is TaskKind.artist_catalog


async def test_task_params_survive_the_round_trip(
    repository: SqlAlchemyCatalogRepository,
) -> None:
    params = {"market": "DE", "include_groups": ["album"], "fetch_full_tracks": False}
    task = make_task(params=params, target="some-artist")
    await repository.save_task(task)

    stored = await repository.get_task(task.id)

    assert stored is not None
    assert stored.params == params
    assert stored.target == "some-artist"
    assert stored.parent_id is None


async def test_an_unknown_task_reads_as_none(repository: SqlAlchemyCatalogRepository) -> None:
    assert await repository.get_task(uuid4()) is None


async def test_recent_tasks_respects_the_limit(
    repository: SqlAlchemyCatalogRepository,
) -> None:
    for _ in range(3):
        await repository.save_task(make_task())

    assert len(await repository.recent_tasks(2)) == 2


async def test_table_counts_covers_the_main_entities(
    repository: SqlAlchemyCatalogRepository,
) -> None:
    counts = await repository.table_counts()

    assert set(counts) == {
        "artists",
        "albums",
        "tracks",
        "playlists",
        "raw_payloads",
        "tasks",
        "task_entities",
    }
    assert all(value == 0 for value in counts.values())


async def test_empty_input_is_a_no_op(repository: SqlAlchemyCatalogRepository) -> None:
    await repository.upsert_artists([])
    await repository.upsert_albums([])
    await repository.upsert_tracks([])
    await repository.upsert_artist_credits([])
    await repository.upsert_raw_payloads([])
    await repository.upsert_artist_album_links([])

    assert all(value == 0 for value in (await repository.table_counts()).values())


# --- simplified albums -----------------------------------------------------


def simplified(full: Album) -> Album:
    """Strip an album down to what a track embeds: no label, popularity or external ids."""
    return replace(
        full,
        label=None,
        popularity=None,
        copyrights=(),
        external_ids=ExternalIds(),
        available_markets=(),
    )


async def test_a_stub_fills_in_an_album_we_only_had_an_identity_for(
    repository: SqlAlchemyCatalogRepository, session: AsyncSession
) -> None:
    await repository.upsert_artists([make_artist()])
    # Resolving a track's album mints a bare row before anything is known about it.
    await repository.upsert_album_stubs([simplified(make_album())])

    row = (await session.execute(select(AlbumRow))).scalars().one()
    assert row.name == "OK Computer"
    assert row.release_date == date(1997, 5, 28)
    assert row.album_type is AlbumType.album


async def test_a_stub_never_clears_what_a_full_fetch_supplied(
    repository: SqlAlchemyCatalogRepository, session: AsyncSession
) -> None:
    """The regression this path exists to prevent."""
    await repository.upsert_artists([make_artist()])
    await repository.upsert_albums([make_album()])

    await repository.upsert_album_stubs([simplified(make_album(name="Renamed"))])

    session.expire_all()
    row = (await session.execute(select(AlbumRow))).scalars().one()
    assert row.name == "Renamed"  # the stub does know the name
    assert row.label == "XL Recordings"  # and must not erase what it does not
    assert row.popularity == 71
    assert row.upc == "00602577246241"


async def test_a_stub_leaves_copyrights_alone(
    repository: SqlAlchemyCatalogRepository, session: AsyncSession
) -> None:
    await repository.upsert_artists([make_artist()])
    await repository.upsert_albums([make_album()])

    await repository.upsert_album_stubs([simplified(make_album())])

    assert await count(session, AlbumCopyrightRow) == 1


async def test_a_full_fetch_still_overwrites_a_stub(
    repository: SqlAlchemyCatalogRepository, session: AsyncSession
) -> None:
    await repository.upsert_artists([make_artist()])
    await repository.upsert_album_stubs([simplified(make_album())])

    await repository.upsert_albums([make_album()])

    session.expire_all()
    row = (await session.execute(select(AlbumRow))).scalars().one()
    assert row.label == "XL Recordings"


async def test_a_stub_mints_its_credited_artists(
    repository: SqlAlchemyCatalogRepository, session: AsyncSession
) -> None:
    await repository.upsert_album_stubs([simplified(make_album())])

    assert await count(session, ArtistRow) == 1
    assert await count(session, AlbumArtistRow) == 1


async def test_stubbing_nothing_is_a_no_op(
    repository: SqlAlchemyCatalogRepository, session: AsyncSession
) -> None:
    await repository.upsert_album_stubs([])

    assert await count(session, AlbumRow) == 0


# --- playlist freshness -----------------------------------------------------


async def test_items_are_vouched_for_only_once_they_are_stored(
    repository: SqlAlchemyCatalogRepository, session: AsyncSession
) -> None:
    await repository.upsert_playlists([make_playlist()])

    session.expire_all()
    row = (await session.execute(select(PlaylistRow))).scalars().one()
    # Seeing the playlist is not the same as storing what is in it.
    assert row.snapshot_id == "snap-1"
    assert row.items_snapshot_id is None


async def test_marking_records_the_snapshot_and_the_time(
    repository: SqlAlchemyCatalogRepository, session: AsyncSession
) -> None:
    await repository.upsert_playlists([make_playlist()])
    await repository.replace_playlist_tracks(sid(PLAYLIST_ID), [make_playlist_track()])

    await repository.mark_playlist_items_fetched(sid(PLAYLIST_ID), "snap-1", MARKED_AT)

    session.expire_all()
    row = (await session.execute(select(PlaylistRow))).scalars().one()
    assert row.items_snapshot_id == "snap-1"
    assert row.items_fetched_at == MARKED_AT


async def test_only_marked_playlists_are_reported_as_stored(
    repository: SqlAlchemyCatalogRepository,
) -> None:
    await repository.upsert_playlists([make_playlist(), make_playlist(source_id=sid("other"))])
    await repository.mark_playlist_items_fetched(sid(PLAYLIST_ID), "snap-1", MARKED_AT)

    assert await repository.playlist_item_snapshots() == {PLAYLIST_ID: "snap-1"}


# --- choosing artists to deepen ---------------------------------------------


async def deepened(
    repository: SqlAlchemyCatalogRepository,
    kind: TaskKind,
    scope: DeepScope = DeepScope.primary,
) -> set[str]:
    owed = await repository.artists_to_deepen(
        sources=[kind], scope=scope, stale_before=ALWAYS_STALE
    )
    return {source_id.value for source_id in owed}


async def saw(
    repository: SqlAlchemyCatalogRepository,
    kind: TaskKind,
    links: list[EntityLink],
    entity_type: EntityType = EntityType.artist,
) -> None:
    task = make_task(kind=kind)
    await repository.save_task(task)
    await repository.link_entities(task.id, entity_type, links)


async def test_a_primary_credit_is_owed(repository: SqlAlchemyCatalogRepository) -> None:
    await repository.upsert_albums([make_album()])
    await saw(
        repository,
        TaskKind.saved_albums,
        [EntityLink(source_id=sid(ALBUM_ID))],
        entity_type=EntityType.album,
    )

    assert await deepened(repository, TaskKind.saved_albums) == {ARTIST_ID}


async def test_a_featured_credit_needs_the_wider_scope(
    repository: SqlAlchemyCatalogRepository,
) -> None:
    album = make_album(
        artists=(
            make_artist_credit(source_id=sid(ARTIST_ID), name="Radiohead"),
            make_artist_credit(),
        ),
    )
    await repository.upsert_albums([album])
    await saw(
        repository,
        TaskKind.saved_albums,
        [EntityLink(source_id=sid(ALBUM_ID))],
        entity_type=EntityType.album,
    )

    assert await deepened(repository, TaskKind.saved_albums) == {ARTIST_ID}
    assert await deepened(repository, TaskKind.saved_albums, DeepScope.all) == {
        ARTIST_ID,
        GUEST_ID,
    }


async def test_another_source_is_not_selected(repository: SqlAlchemyCatalogRepository) -> None:
    await repository.upsert_albums([make_album()])
    await saw(
        repository,
        TaskKind.saved_albums,
        [EntityLink(source_id=sid(ALBUM_ID))],
        entity_type=EntityType.album,
    )

    assert await deepened(repository, TaskKind.my_playlists) == set()


async def test_an_enumerated_artist_is_owed_in_either_scope(
    repository: SqlAlchemyCatalogRepository,
) -> None:
    await repository.upsert_artists([make_artist()])
    await saw(
        repository,
        TaskKind.followed_artists,
        [EntityLink(source_id=sid(ARTIST_ID), role=TaskEntityRole.member)],
    )

    assert await deepened(repository, TaskKind.followed_artists) == {ARTIST_ID}


async def test_a_recently_fetched_artist_is_left_alone(
    repository: SqlAlchemyCatalogRepository,
) -> None:
    await repository.upsert_artists([make_artist()])
    await saw(
        repository,
        TaskKind.followed_artists,
        [EntityLink(source_id=sid(ARTIST_ID), role=TaskEntityRole.member)],
    )

    owed = await repository.artists_to_deepen(
        sources=[TaskKind.followed_artists],
        scope=DeepScope.primary,
        # An upsert stamps `fetched_at` with now, which is after this cutoff.
        stale_before=MARKED_AT,
    )

    assert owed == []


async def test_no_sources_selects_nobody(repository: SqlAlchemyCatalogRepository) -> None:
    await repository.upsert_artists([make_artist()])

    assert (
        await repository.artists_to_deepen(sources=[], scope=DeepScope.all, stale_before=MARKED_AT)
        == []
    )


# --- status -----------------------------------------------------------------


async def test_status_counts_what_is_stored_and_what_is_owed(
    repository: SqlAlchemyCatalogRepository,
) -> None:
    await repository.upsert_albums([make_album()])
    await saw(
        repository,
        TaskKind.saved_albums,
        [EntityLink(source_id=sid(ALBUM_ID))],
        entity_type=EntityType.album,
    )
    await repository.upsert_playlists([make_playlist(), make_playlist(source_id=sid("other"))])
    await repository.replace_playlist_tracks(sid(PLAYLIST_ID), [make_playlist_track()])
    await repository.mark_playlist_items_fetched(sid(PLAYLIST_ID), "snap-1", MARKED_AT)

    status = await repository.library_status(MARKED_AT)

    assert status.playlists == 2
    assert status.playlists_fresh == 1
    assert status.playlists_stale == 1
    assert status.playlist_tracks == 1
    assert status.albums == 1
    # The album's credited artist is a stub, so it has never been fetched and is owed.
    assert status.artists_never_fetched == 1
    assert status.deepen_remaining == 1


# --- remembered refusals ----------------------------------------------------


def a_limit(group: str = "me", minutes: int = 40) -> RateLimit:
    return RateLimit(
        endpoint_group=group,
        endpoint=f"/{group}/playlists",
        resets_at=MARKED_AT + timedelta(minutes=minutes),
        observed_at=MARKED_AT,
    )


async def test_a_refusal_is_readable_back(repository: SqlAlchemyCatalogRepository) -> None:
    await repository.record_rate_limit(a_limit())

    stored = await repository.rate_limits()

    assert [limit.endpoint_group for limit in stored] == ["me"]
    assert stored[0].resets_at == MARKED_AT + timedelta(minutes=40)


async def test_a_newer_refusal_replaces_the_group(
    repository: SqlAlchemyCatalogRepository,
) -> None:
    """An older refusal says nothing once the same group has been refused again."""
    await repository.record_rate_limit(a_limit(minutes=40))

    await repository.record_rate_limit(a_limit(minutes=90))

    stored = await repository.rate_limits()
    assert len(stored) == 1
    assert stored[0].resets_at == MARKED_AT + timedelta(minutes=90)


async def test_groups_are_kept_apart(repository: SqlAlchemyCatalogRepository) -> None:
    await repository.record_rate_limit(a_limit("me"))
    await repository.record_rate_limit(a_limit("search"))

    assert [limit.endpoint_group for limit in await repository.rate_limits()] == ["me", "search"]


async def test_catalog_shape_averages_the_walks_done(
    repository: SqlAlchemyCatalogRepository,
) -> None:
    await repository.upsert_albums([make_album(), make_album(source_id=sid(GUEST_ID))])
    await repository.upsert_artist_album_links(
        [make_link(), make_link(album_source_id=sid(GUEST_ID))]
    )

    shape = await repository.catalog_shape()

    assert shape.walked_artists == 1
    assert shape.album_edges == 2
    assert shape.albums_per_artist == 2.0


async def test_an_unwalked_catalog_has_no_average(
    repository: SqlAlchemyCatalogRepository,
) -> None:
    """A dash beats a made-up number: the old constant was wrong by 200x."""
    assert (await repository.catalog_shape()).albums_per_artist is None
