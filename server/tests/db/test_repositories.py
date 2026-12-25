from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import TypedDict
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from uyecat.app.tasks import (
    commit_progress,
)
from uyecat.domain.models import (
    DEFAULT_CATALOG_PROFILE,
    Album,
    AlbumGroup,
    AlbumProfile,
    AlbumType,
    CatalogProfile,
    DeepScope,
    EntityLink,
    EntityType,
    ExternalIds,
    Image,
    PlaylistFilter,
    RateLimit,
    RawCursor,
    TaskEntityRole,
    TaskKind,
    TaskListFilter,
    TaskStatus,
)
from uyecat.domain.ports import (
    UnitOfWorkFactory,
)
from uyecat.infra.spotify.mappers import (
    to_track,
)
from uyecat.infra.spotify.schemas import (
    SimplifiedTrackSchema,
    TrackSchema,
)
from uyecat_tests.factories import (
    ALBUM_ID,
    ARTIST_ID,
    GUEST_ID,
    PLAYLIST_ID,
    TRACK_ID,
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
from uyemanager.infra.db.models import (
    AlbumArtistRow,
    AlbumCopyrightRow,
    AlbumExternalIdRow,
    AlbumImageRow,
    AlbumMarketRow,
    AlbumRow,
    AlbumTrackRow,
    ArtistGenreRow,
    ArtistImageRow,
    ArtistRow,
    GenreRow,
    PlaylistRow,
    TrackArtistRow,
    TrackExternalIdRow,
    TrackRow,
)
from uyemanager.infra.db.repository_set import (
    SqlAlchemyRepositories,
)
from uyemanager.infra.db.uow import (
    SqlAlchemyUnitOfWork,
)

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

MARKED_AT = datetime(2026, 9, 20, tzinfo=UTC)
# Far enough ahead that everything counts as stale, so selection tests isolate selection.
ALWAYS_STALE = datetime(2099, 1, 1, tzinfo=UTC)


class _DeepenSelection(TypedDict):
    sources: list[TaskKind]
    scope: DeepScope
    stale_before: datetime
    profile: CatalogProfile


async def count(session: AsyncSession, model: type[object]) -> int:
    return (await session.execute(select(func.count()).select_from(model))).scalar_one()


async def album_tracks(session: AsyncSession) -> list[tuple[str, str, int, int]]:
    """Which album lists which track, and as what number, by provider ids."""
    rows = await session.execute(
        select(
            AlbumExternalIdRow.external_id,
            TrackExternalIdRow.external_id,
            AlbumTrackRow.disc_number,
            AlbumTrackRow.track_number,
        )
        .join(AlbumExternalIdRow, AlbumExternalIdRow.album_id == AlbumTrackRow.album_id)
        .join(TrackExternalIdRow, TrackExternalIdRow.track_id == AlbumTrackRow.track_id)
    )
    return sorted(tuple(row) for row in rows)


async def seed_album(repository: SqlAlchemyRepositories) -> None:
    await repository.catalog.upsert_artists([make_artist()])
    await repository.catalog.upsert_albums([make_album()])
    await repository.catalog.upsert_artist_album_links([make_link()])


# --- artists ---------------------------------------------------------------


async def test_artist_round_trips_with_genres_and_images(
    repository: SqlAlchemyRepositories,
) -> None:
    await repository.catalog.upsert_artists([make_artist()])

    stored = await repository.queries.get_artist(sid(ARTIST_ID))

    assert stored is not None
    assert stored.name == "Radiohead"
    assert stored.popularity == 79
    assert stored.followers_total == 9123456
    assert stored.genres == ("alternative rock", "art rock")
    assert stored.images == (Image(url="https://i.scdn.co/image/large", width=640, height=640),)


async def test_unknown_artist_reads_as_none(repository: SqlAlchemyRepositories) -> None:
    assert await repository.queries.get_artist(sid("missing")) is None


async def test_re_upserting_an_artist_updates_instead_of_duplicating(
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:
    await repository.catalog.upsert_artists([make_artist()])
    await repository.catalog.upsert_artists(
        [make_artist(name="Radiohead (remastered)", popularity=80)]
    )

    stored = await repository.queries.get_artist(sid(ARTIST_ID))
    assert stored is not None
    assert stored.name == "Radiohead (remastered)"
    assert stored.popularity == 80
    assert (await repository.queries.table_counts())["artists"] == 1
    assert await count(session, ArtistImageRow) == 1


async def test_shrinking_a_collection_removes_the_stale_rows(
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:
    await repository.catalog.upsert_artists([make_artist()])
    await repository.catalog.upsert_artists([make_artist(genres=(), images=())])

    assert await count(session, ArtistGenreRow) == 0
    assert await count(session, ArtistImageRow) == 0


async def test_genres_are_shared_between_artists(
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:
    await repository.catalog.upsert_artists(
        [
            make_artist(genres=("art rock",)),
            make_artist(source_id=sid("other"), name="Other", genres=("art rock", "ambient")),
        ]
    )

    assert await count(session, GenreRow) == 2


async def test_collaborator_placeholders_are_inserted(
    repository: SqlAlchemyRepositories,
) -> None:
    await repository.catalog.upsert_artist_credits([make_artist_credit()])

    stored = await repository.queries.get_artist(sid(GUEST_ID))
    assert stored is not None
    assert stored.name == "Guest Player"


async def test_a_placeholder_never_downgrades_a_scraped_artist(
    repository: SqlAlchemyRepositories,
) -> None:
    await repository.catalog.upsert_artists([make_artist()])
    await repository.catalog.upsert_artist_credits(
        [make_artist_credit(source_id=sid(ARTIST_ID), name="stale")]
    )

    stored = await repository.queries.get_artist(sid(ARTIST_ID))
    assert stored is not None
    assert stored.name == "Radiohead"
    assert stored.popularity == 79


async def test_duplicate_placeholders_in_one_call_are_collapsed(
    repository: SqlAlchemyRepositories,
) -> None:
    await repository.catalog.upsert_artist_credits(
        [make_artist_credit(), make_artist_credit(name="Renamed")]
    )

    assert (await repository.queries.table_counts())["artists"] == 1


async def test_find_artists_by_name_matches_case_insensitively(
    repository: SqlAlchemyRepositories,
) -> None:
    await repository.catalog.upsert_artists([make_artist()])

    found = await repository.queries.find_artists_by_name("radio", limit=5)
    assert [a.source_id.value for a in found] == [ARTIST_ID]
    assert await repository.queries.find_artists_by_name("nobody", limit=5) == []


async def test_find_artists_prefers_fully_scraped_rows(
    repository: SqlAlchemyRepositories,
) -> None:
    await repository.catalog.upsert_artist_credits(
        [make_artist_credit(source_id=sid("stub-1"), name="Radio Stub")]
    )
    await repository.catalog.upsert_artists([make_artist(name="Radio Full")])

    matches = await repository.queries.find_artists_by_name("Radio", limit=5)

    assert matches[0].source_id.value == ARTIST_ID


async def test_find_artists_puts_the_exact_name_first(
    repository: SqlAlchemyRepositories,
) -> None:
    """`show artist Low` must not open whoever sorts before Low."""
    await repository.catalog.upsert_artists(
        [make_artist(name="Low"), make_artist(source_id=sid("other"), name="Flow")]
    )

    [found] = await repository.queries.find_artists_by_name("low", limit=1)

    assert found.name == "Low"


@pytest.mark.parametrize("name", ["100%", "a_b"])
async def test_find_artists_takes_wildcards_literally(
    repository: SqlAlchemyRepositories, name: str
) -> None:
    await repository.catalog.upsert_artists(
        [make_artist(name="1000 axb"), make_artist(source_id=sid("other"), name=f"The {name}")]
    )

    found = await repository.queries.find_artists_by_name(name, limit=5)

    assert [artist.name for artist in found] == [f"The {name}"]


async def test_tasks_are_filtered_by_a_literal_target(
    repository: SqlAlchemyRepositories,
) -> None:
    for target in ("a_b", "axb"):
        await repository.tasks.save_task(make_task(target=target))

    found, total = await repository.tasks.list_tasks(
        TaskListFilter(target="a_b"), limit=5, offset=0
    )

    assert ([task.target for task in found], total) == (["a_b"], 1)


# --- albums ----------------------------------------------------------------


async def test_album_children_are_persisted(
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:
    await repository.catalog.upsert_artists([make_artist()])
    await repository.catalog.upsert_albums([make_album()])

    assert await count(session, AlbumImageRow) == 1
    assert await count(session, AlbumCopyrightRow) == 1
    assert await count(session, AlbumMarketRow) == 2


async def test_album_credits_mint_the_artist_identity(
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:
    """Resolving credits creates the artist row, so a credit can never dangle."""
    await repository.catalog.upsert_albums([make_album()])

    assert await count(session, ArtistRow) == 1
    assert await count(session, AlbumArtistRow) == 1
    stored = await repository.queries.get_artist(sid(ARTIST_ID))
    assert stored is not None
    assert stored.is_stub is True


async def test_artist_album_links_carry_the_group(
    repository: SqlAlchemyRepositories,
) -> None:
    await seed_album(repository)

    artist = await repository.queries.get_artist(sid(ARTIST_ID))
    assert artist is not None
    assert artist.id is not None
    releases = await repository.queries.artist_releases(artist.id)

    assert [(item.album_source_id, item.album_group) for item in releases] == [
        (ALBUM_ID, AlbumGroup.album)
    ]


async def test_an_album_group_change_is_applied_in_place(
    repository: SqlAlchemyRepositories,
) -> None:
    await seed_album(repository)
    await repository.catalog.upsert_artist_album_links(
        [make_link(album_group=AlbumGroup.compilation)]
    )

    artist = await repository.queries.get_artist(sid(ARTIST_ID))
    assert artist is not None
    assert artist.id is not None
    releases = await repository.queries.artist_releases(artist.id)

    assert len(releases) == 1
    assert releases[0].album_group is AlbumGroup.compilation


# --- tracks ----------------------------------------------------------------


async def test_tracks_and_their_credits_are_persisted(
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:
    await seed_album(repository)
    await repository.catalog.upsert_tracks([make_track()])

    assert await count(session, TrackRow) == 1
    assert await count(session, TrackArtistRow) == 1


async def test_re_upserting_tracks_is_idempotent(
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:
    await seed_album(repository)
    await repository.catalog.upsert_tracks([make_track()])
    await repository.catalog.upsert_tracks([make_track(name="Airbag (remaster)")])

    assert await count(session, TrackRow) == 1
    assert await count(session, TrackArtistRow) == 1
    row = (await session.execute(select(TrackRow))).scalars().one()
    assert row.name == "Airbag (remaster)"
    assert row.isrc == "GBAYE9700001"


async def test_a_track_listed_by_two_albums_at_once_is_kept_on_both(
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:
    await repository.catalog.upsert_tracks(
        [
            make_track(source_id=sid("t"), album_source_id=sid("a"), track_number=3),
            make_track(source_id=sid("t"), album_source_id=sid("b"), disc_number=2),
        ]
    )

    assert await album_tracks(session) == [("a", "t", 1, 3), ("b", "t", 2, 1)]
    row = (await session.execute(select(TrackRow))).scalar_one()
    last = select(AlbumExternalIdRow.external_id).where(AlbumExternalIdRow.album_id == row.album_id)
    assert (await session.execute(last)).scalar_one() == "b"  # the album it was last written with


async def test_an_album_written_again_keeps_the_tracks_it_no_longer_lists(
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:
    """Another market lists a substitute; what the first one listed stays."""
    for track in ("original", "substitute"):
        await repository.catalog.upsert_albums([make_album(source_id=sid("a"))])
        await repository.catalog.upsert_tracks(
            [make_track(source_id=sid(track), album_source_id=sid("a"))]
        )

    assert await album_tracks(session) == [("a", "original", 1, 1), ("a", "substitute", 1, 1)]


async def test_a_number_on_an_album_changes_only_when_the_payload_carries_it(
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:
    for payload in (
        {"id": "t", "name": "T", "disc_number": 2, "track_number": 7},
        {"id": "t", "name": "T", "track_number": 8},
        {"id": "t", "name": "T"},
    ):
        track = to_track(SimplifiedTrackSchema.model_validate(payload), sid("a"))
        assert track is not None
        await repository.catalog.upsert_tracks([track])

    assert await album_tracks(session) == [("a", "t", 2, 8)]


async def test_deleting_an_album_cascades_to_its_tracks(
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:
    await seed_album(repository)
    await repository.catalog.upsert_tracks([make_track()])

    album_pk = (
        await session.execute(
            select(AlbumExternalIdRow.album_id).where(AlbumExternalIdRow.external_id == ALBUM_ID)
        )
    ).scalar_one()
    await session.execute(delete(AlbumRow).where(AlbumRow.id == album_pk))

    assert await count(session, TrackRow) == 0
    assert await count(session, AlbumTrackRow) == 0


async def test_release_summary_reports_stored_track_counts(
    repository: SqlAlchemyRepositories,
) -> None:
    await seed_album(repository)
    await repository.catalog.upsert_tracks([make_track()])

    artist = await repository.queries.get_artist(sid(ARTIST_ID))
    assert artist is not None
    assert artist.id is not None
    releases = await repository.queries.artist_releases(artist.id)

    assert len(releases) == 1
    assert releases[0].name == "OK Computer"
    assert releases[0].total_tracks == 12
    assert releases[0].tracks_stored == 1
    assert releases[0].album_group is AlbumGroup.album


async def test_a_shared_track_counts_for_every_album_that_lists_it(
    repository: SqlAlchemyRepositories,
) -> None:
    await repository.catalog.upsert_artists([make_artist()])
    for album in ("a", "b"):
        await repository.catalog.upsert_albums([make_album(source_id=sid(album))])
        await repository.catalog.upsert_artist_album_links([make_link(album_source_id=sid(album))])
        await repository.catalog.upsert_tracks([make_track(album_source_id=sid(album))])

    artist = await repository.queries.get_artist(sid(ARTIST_ID))
    assert artist is not None
    assert artist.id is not None
    releases = await repository.queries.artist_releases(artist.id)

    assert {r.album_source_id: r.tracks_stored for r in releases} == {"a": 1, "b": 1}


async def test_release_summary_handles_albums_without_tracks(
    repository: SqlAlchemyRepositories,
) -> None:
    await seed_album(repository)

    artist = await repository.queries.get_artist(sid(ARTIST_ID))
    assert artist is not None
    assert artist.id is not None
    assert (await repository.queries.artist_releases(artist.id))[0].tracks_stored == 0


# --- raw payloads and runs -------------------------------------------------


async def test_raw_payloads_are_replaced_on_refetch(
    repository: SqlAlchemyRepositories,
) -> None:
    await repository.payloads.upsert_raw_payloads([make_raw_payload()])
    await repository.payloads.upsert_raw_payloads(
        [make_raw_payload(payload={"id": ARTIST_ID, "v": 2})]
    )

    assert (await repository.queries.table_counts())["raw_payloads"] == 1


async def test_the_same_entity_can_have_payloads_from_several_endpoints(
    repository: SqlAlchemyRepositories,
) -> None:
    await repository.payloads.upsert_raw_payloads(
        [make_raw_payload(), make_raw_payload(endpoint="/search")]
    )

    assert (await repository.queries.table_counts())["raw_payloads"] == 2


async def test_raw_payload_pages_use_stable_timestamp_and_row_cursor(
    repository: SqlAlchemyRepositories,
) -> None:
    earlier = MARKED_AT - timedelta(days=1)
    await repository.payloads.upsert_raw_payloads(
        [
            make_raw_payload(endpoint="/first", fetched_at=MARKED_AT),
            make_raw_payload(endpoint="/earlier", fetched_at=earlier),
            make_raw_payload(endpoint="/second", fetched_at=MARKED_AT),
        ]
    )
    through_id = await repository.payloads.max_raw_payload_id()
    first = await repository.payloads.raw_payload_page(
        after=None, through_id=through_id, endpoint=None, limit=2
    )
    assert [item.endpoint for item in first] == ["/earlier", "/first"]
    assert all(item.entity_source_id.key == sid(ARTIST_ID).key for item in first)
    assert first[-1].row_id is not None

    remaining = await repository.payloads.raw_payload_page(
        after=RawCursor(first[-1].fetched_at, first[-1].row_id),
        through_id=through_id,
        endpoint=None,
        limit=2,
    )
    assert [item.endpoint for item in remaining] == ["/second"]
    await repository.payloads.upsert_raw_payloads(
        [make_raw_payload(endpoint="/later", fetched_at=MARKED_AT)]
    )
    assert [
        item.endpoint
        for item in await repository.payloads.raw_payload_page(
            after=None, through_id=through_id, endpoint=None, limit=10
        )
    ] == ["/earlier", "/first", "/second"]


async def test_tasks_are_updated_in_place_and_listed_newest_first(
    repository: SqlAlchemyRepositories,
) -> None:
    task = make_task()
    await repository.tasks.save_task(task)
    task.status = TaskStatus.succeeded
    task.counters = {"albums": 3, "tracks": 40}
    await repository.tasks.save_task(task)

    tasks = await repository.tasks.recent_tasks(5)

    assert len(tasks) == 1
    assert tasks[0].status is TaskStatus.succeeded
    assert tasks[0].counters == {"albums": 3, "tracks": 40}
    assert tasks[0].kind is TaskKind.artist_catalog


async def test_task_params_survive_the_round_trip(
    repository: SqlAlchemyRepositories,
) -> None:
    params = {"market": "DE", "include_groups": ["album"], "fetch_full_tracks": False}
    task = make_task(params=params, target="some-artist")
    await repository.tasks.save_task(task)

    stored = await repository.tasks.get_task(task.id)

    assert stored is not None
    assert stored.params == params
    assert stored.target == "some-artist"
    assert stored.parent_id is None


async def test_an_unknown_task_reads_as_none(repository: SqlAlchemyRepositories) -> None:
    assert await repository.tasks.get_task(uuid4()) is None


async def test_recent_tasks_respects_the_limit(
    repository: SqlAlchemyRepositories,
) -> None:
    for _ in range(3):
        await repository.tasks.save_task(make_task())

    assert len(await repository.tasks.recent_tasks(2)) == 2


async def test_table_counts_covers_the_main_entities(
    repository: SqlAlchemyRepositories,
) -> None:
    counts = await repository.queries.table_counts()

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


async def test_empty_input_is_a_no_op(repository: SqlAlchemyRepositories) -> None:
    await repository.catalog.upsert_artists([])
    await repository.catalog.upsert_albums([])
    await repository.catalog.upsert_tracks([])
    await repository.catalog.upsert_artist_credits([])
    await repository.payloads.upsert_raw_payloads([])
    await repository.catalog.upsert_artist_album_links([])

    assert all(value == 0 for value in (await repository.queries.table_counts()).values())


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
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:
    await repository.catalog.upsert_artists([make_artist()])
    # Resolving a track's album mints a bare row before anything is known about it.
    await repository.catalog.upsert_album_stubs([simplified(make_album())])

    row = (await session.execute(select(AlbumRow))).scalars().one()
    assert row.name == "OK Computer"
    assert row.release_date == date(1997, 5, 28)
    assert row.album_type is AlbumType.album


async def test_a_stub_never_clears_what_a_full_fetch_supplied(
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:
    """The regression this path exists to prevent."""
    await repository.catalog.upsert_artists([make_artist()])
    await repository.catalog.upsert_albums([make_album()])

    await repository.catalog.upsert_album_stubs([simplified(make_album(name="Renamed"))])

    session.expire_all()
    row = (await session.execute(select(AlbumRow))).scalars().one()
    assert row.name == "Renamed"  # the stub does know the name
    assert row.label == "XL Recordings"  # and must not erase what it does not
    assert row.popularity == 71
    assert row.upc == "00602577246241"


async def test_a_stub_leaves_copyrights_alone(
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:
    await repository.catalog.upsert_artists([make_artist()])
    await repository.catalog.upsert_albums([make_album()])

    await repository.catalog.upsert_album_stubs([simplified(make_album())])

    assert await count(session, AlbumCopyrightRow) == 1


async def test_a_full_fetch_still_overwrites_a_stub(
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:
    await repository.catalog.upsert_artists([make_artist()])
    await repository.catalog.upsert_album_stubs([simplified(make_album())])

    await repository.catalog.upsert_albums([make_album()])

    session.expire_all()
    row = (await session.execute(select(AlbumRow))).scalars().one()
    assert row.label == "XL Recordings"


async def test_a_stub_mints_its_credited_artists(
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:
    await repository.catalog.upsert_album_stubs([simplified(make_album())])

    assert await count(session, ArtistRow) == 1
    assert await count(session, AlbumArtistRow) == 1


async def test_stubbing_nothing_is_a_no_op(
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:
    await repository.catalog.upsert_album_stubs([])

    assert await count(session, AlbumRow) == 0


# --- playlist freshness -----------------------------------------------------


async def test_items_are_vouched_for_only_once_they_are_stored(
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:
    await repository.catalog.upsert_playlists([make_playlist()])

    session.expire_all()
    row = (await session.execute(select(PlaylistRow))).scalars().one()
    # Seeing the playlist is not the same as storing what is in it.
    assert row.snapshot_id == "snap-1"
    assert row.items_snapshot_id is None


async def test_marking_records_the_snapshot_and_the_time(
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:
    await repository.catalog.upsert_playlists([make_playlist()])
    await repository.catalog.replace_playlist_tracks(sid(PLAYLIST_ID), [make_playlist_track()])

    await repository.catalog.mark_playlist_items_fetched(sid(PLAYLIST_ID), "snap-1", MARKED_AT)

    session.expire_all()
    row = (await session.execute(select(PlaylistRow))).scalars().one()
    assert row.items_snapshot_id == "snap-1"
    assert row.items_fetched_at == MARKED_AT


async def test_only_marked_playlists_are_reported_as_stored(
    repository: SqlAlchemyRepositories,
) -> None:
    await repository.catalog.upsert_playlists(
        [make_playlist(), make_playlist(source_id=sid("other"))]
    )
    await repository.catalog.mark_playlist_items_fetched(sid(PLAYLIST_ID), "snap-1", MARKED_AT)

    assert await repository.queries.playlist_item_snapshots() == {PLAYLIST_ID: "snap-1"}


async def test_stored_snapshots_can_be_limited_to_those_read_since(
    repository: SqlAlchemyRepositories,
) -> None:
    await repository.catalog.upsert_playlists([make_playlist()])
    await repository.catalog.mark_playlist_items_fetched(sid(PLAYLIST_ID), "snap-1", MARKED_AT)

    async def since(moment: datetime) -> dict[str, str]:
        return await repository.queries.playlist_item_snapshots(since=moment)

    assert await since(MARKED_AT) == {PLAYLIST_ID: "snap-1"}
    assert await since(MARKED_AT + timedelta(seconds=1)) == {}


# --- choosing artists to deepen ---------------------------------------------


async def deepened(
    repository: SqlAlchemyRepositories,
    kind: TaskKind,
    scope: DeepScope = DeepScope.primary,
) -> set[str]:
    return set(await owed(repository, [kind], scope, ALWAYS_STALE))


async def owed(
    repository: SqlAlchemyRepositories,
    sources: list[TaskKind],
    scope: DeepScope,
    stale_before: datetime,
) -> list[str]:
    page = await repository.queries.artists_to_deepen_page(
        sources=sources,
        scope=scope,
        stale_before=stale_before,
        profile=DEFAULT_CATALOG_PROFILE,
        after_id=0,
        through_id=await repository.queries.max_artist_id(),
        limit=100,
    )
    return [item.source_id.value for item in page]


async def saw(
    repository: SqlAlchemyRepositories,
    kind: TaskKind,
    links: list[EntityLink],
    entity_type: EntityType = EntityType.artist,
) -> None:
    task = make_task(kind=kind)
    await repository.tasks.save_task(task)
    await repository.provenance.link_entities(task.id, entity_type, links)


async def test_a_primary_credit_is_owed(repository: SqlAlchemyRepositories) -> None:
    await repository.catalog.upsert_albums([make_album()])
    await saw(
        repository,
        TaskKind.saved_albums,
        [EntityLink(source_id=sid(ALBUM_ID))],
        entity_type=EntityType.album,
    )

    assert await deepened(repository, TaskKind.saved_albums) == {ARTIST_ID}


async def test_a_featured_credit_needs_the_wider_scope(
    repository: SqlAlchemyRepositories,
) -> None:
    album = make_album(
        artists=(
            make_artist_credit(source_id=sid(ARTIST_ID), name="Radiohead"),
            make_artist_credit(),
        ),
    )
    await repository.catalog.upsert_albums([album])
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


@pytest.mark.parametrize(
    ("playlists", "scope", "expected"),
    [
        (PlaylistFilter(owner_id="me"), DeepScope.primary, {ARTIST_ID}),
        (PlaylistFilter(owner_id="me"), DeepScope.all, {ARTIST_ID, GUEST_ID}),
        (PlaylistFilter(playlist_id="theirs"), DeepScope.all, {"stranger"}),
        (PlaylistFilter(owner_id="me", playlist_id="theirs"), DeepScope.all, set()),
        (None, DeepScope.primary, {ARTIST_ID, "stranger"}),
    ],
)
async def test_artists_can_be_taken_from_some_playlists_only(
    repository: SqlAlchemyRepositories,
    playlists: PlaylistFilter | None,
    scope: DeepScope,
    expected: set[str],
) -> None:
    own = make_track(artists=(make_artist_credit(source_id=sid(ARTIST_ID)), make_artist_credit()))
    other = make_track(
        source_id=sid("other-track"), artists=(make_artist_credit(source_id=sid("stranger")),)
    )
    await repository.catalog.upsert_tracks([own, other])
    await saw(
        repository,
        TaskKind.my_playlists,
        [EntityLink(source_id=track.source_id) for track in (own, other)],
        entity_type=EntityType.track,
    )
    for value, owner, track in (("mine", "me", own), ("theirs", "friend", other)):
        await repository.catalog.upsert_playlists(
            [make_playlist(source_id=sid(value), owner_id=owner)]
        )
        await repository.catalog.replace_playlist_tracks(sid(value), [make_playlist_track(track)])
    selection: _DeepenSelection = {
        "sources": [TaskKind.my_playlists],
        "scope": scope,
        "stale_before": ALWAYS_STALE,
        "profile": DEFAULT_CATALOG_PROFILE,
    }

    page = await repository.queries.artists_to_deepen_page(
        **selection, playlists=playlists, after_id=0, through_id=2**40, limit=10
    )

    assert {item.source_id.value for item in page} == expected
    assert await repository.queries.count_artists_to_deepen(
        **selection, playlists=playlists
    ) == len(expected)


async def test_another_source_is_not_selected(repository: SqlAlchemyRepositories) -> None:
    await repository.catalog.upsert_albums([make_album()])
    await saw(
        repository,
        TaskKind.saved_albums,
        [EntityLink(source_id=sid(ALBUM_ID))],
        entity_type=EntityType.album,
    )

    assert await deepened(repository, TaskKind.my_playlists) == set()


async def test_an_enumerated_artist_is_owed_in_either_scope(
    repository: SqlAlchemyRepositories,
) -> None:
    await repository.catalog.upsert_artists([make_artist()])
    await saw(
        repository,
        TaskKind.followed_artists,
        [EntityLink(source_id=sid(ARTIST_ID), role=TaskEntityRole.member)],
    )

    assert await deepened(repository, TaskKind.followed_artists) == {ARTIST_ID}


async def test_deepen_candidate_count_and_pages_share_one_selection(
    repository: SqlAlchemyRepositories,
) -> None:
    ids = ("artist-a", "artist-b", "artist-c")
    await repository.catalog.upsert_artists([make_artist(source_id=sid(value)) for value in ids])
    await saw(
        repository,
        TaskKind.followed_artists,
        [EntityLink(source_id=sid(value), role=TaskEntityRole.member) for value in ids],
    )
    selection: _DeepenSelection = {
        "sources": [TaskKind.followed_artists],
        "scope": DeepScope.primary,
        "stale_before": ALWAYS_STALE,
        "profile": DEFAULT_CATALOG_PROFILE,
    }
    assert await repository.queries.count_artists_to_deepen(**selection) == 3
    through_id = await repository.queries.max_artist_id()
    first = await repository.queries.artists_to_deepen_page(
        **selection, after_id=0, through_id=through_id, limit=2
    )
    second = await repository.queries.artists_to_deepen_page(
        **selection, after_id=first[-1].internal_id, through_id=through_id, limit=2
    )
    assert [item.source_id.value for item in first + second] == list(ids)

    await repository.catalog.upsert_artists([make_artist(source_id=sid("artist-d"))])
    await saw(
        repository,
        TaskKind.followed_artists,
        [EntityLink(source_id=sid("artist-d"), role=TaskEntityRole.member)],
    )
    assert (
        await repository.queries.artists_to_deepen_page(
            **selection, after_id=second[-1].internal_id, through_id=through_id, limit=2
        )
        == []
    )


async def test_only_a_completed_catalog_is_left_alone(
    repository: SqlAlchemyRepositories,
) -> None:
    await repository.catalog.upsert_artists([make_artist()])
    await saw(
        repository,
        TaskKind.followed_artists,
        [EntityLink(source_id=sid(ARTIST_ID), role=TaskEntityRole.member)],
    )

    selection = ([TaskKind.followed_artists], DeepScope.primary)
    # An upsert stamps `fetched_at` with now, which is after this cutoff.
    assert await owed(repository, *selection, MARKED_AT) == [ARTIST_ID]
    await repository.catalog.mark_catalog_completed(
        sid(ARTIST_ID), DEFAULT_CATALOG_PROFILE, datetime.now(UTC)
    )
    assert await owed(repository, *selection, MARKED_AT) == []


async def test_no_sources_selects_nobody(repository: SqlAlchemyRepositories) -> None:
    await repository.catalog.upsert_artists([make_artist()])

    assert await owed(repository, [], DeepScope.all, MARKED_AT) == []


# --- status -----------------------------------------------------------------


async def test_status_counts_what_is_stored(
    repository: SqlAlchemyRepositories,
) -> None:
    await repository.catalog.upsert_albums([make_album()])
    await saw(
        repository,
        TaskKind.saved_albums,
        [EntityLink(source_id=sid(ALBUM_ID))],
        entity_type=EntityType.album,
    )
    await repository.catalog.upsert_playlists(
        [make_playlist(), make_playlist(source_id=sid("other"))]
    )
    await repository.catalog.replace_playlist_tracks(sid(PLAYLIST_ID), [make_playlist_track()])
    await repository.catalog.mark_playlist_items_fetched(sid(PLAYLIST_ID), "snap-1", MARKED_AT)

    status = await repository.queries.library_status()

    assert status.playlists == 2
    assert status.playlists_fresh == 1
    assert status.playlists_stale == 1
    assert status.playlist_tracks == 1
    assert status.albums == 1
    # The album's credited artist is a stub, so it has never been fetched.
    assert status.artists_never_fetched == 1


async def test_a_playlist_changed_since_it_was_read_is_stale(
    repository: SqlAlchemyRepositories,
) -> None:
    await repository.catalog.upsert_playlists([make_playlist()])
    await repository.catalog.mark_playlist_items_fetched(sid(PLAYLIST_ID), "snap-1", MARKED_AT)
    await repository.catalog.upsert_playlists([make_playlist(snapshot_id="snap-2")])

    status = await repository.queries.library_status()

    assert (status.playlists_fresh, status.playlists_stale) == (0, 1)


# --- remembered refusals ----------------------------------------------------


def a_limit(group: str = "me", minutes: int = 40) -> RateLimit:
    return RateLimit(
        endpoint_group=group,
        endpoint=f"/{group}/playlists",
        resets_at=MARKED_AT + timedelta(minutes=minutes),
        observed_at=MARKED_AT,
    )


async def test_a_refusal_is_readable_back(repository: SqlAlchemyRepositories) -> None:
    await repository.quotas.record_rate_limit(a_limit())

    stored = await repository.quotas.rate_limits()

    assert [limit.endpoint_group for limit in stored] == ["me"]
    assert stored[0].resets_at == MARKED_AT + timedelta(minutes=40)


async def test_a_newer_refusal_replaces_the_group(
    repository: SqlAlchemyRepositories,
) -> None:
    """An older refusal says nothing once the same group has been refused again."""
    await repository.quotas.record_rate_limit(a_limit(minutes=40))

    await repository.quotas.record_rate_limit(a_limit(minutes=90))

    stored = await repository.quotas.rate_limits()
    assert len(stored) == 1
    assert stored[0].resets_at == MARKED_AT + timedelta(minutes=90)


async def test_groups_are_kept_apart(repository: SqlAlchemyRepositories) -> None:
    await repository.quotas.record_rate_limit(a_limit("me"))
    await repository.quotas.record_rate_limit(a_limit("search"))

    assert [limit.endpoint_group for limit in await repository.quotas.rate_limits()] == [
        "me",
        "search",
    ]


async def test_catalog_shape_averages_the_walks_done(
    repository: SqlAlchemyRepositories,
) -> None:
    await repository.catalog.upsert_albums([make_album(), make_album(source_id=sid(GUEST_ID))])
    await repository.catalog.upsert_artist_album_links(
        [make_link(), make_link(album_source_id=sid(GUEST_ID))]
    )

    shape = await repository.queries.catalog_shape([AlbumGroup.album], page_size=50)

    assert shape.walked_artists == 1
    assert shape.album_edges == 2
    assert shape.albums_per_artist == 2.0


async def test_catalog_shape_counts_the_pages_of_the_chosen_groups(
    repository: SqlAlchemyRepositories,
) -> None:
    async def walked(artist: str, group: AlbumGroup, albums: int) -> None:
        ids = [sid(f"{artist}-{group}-{index}") for index in range(albums)]
        await repository.catalog.upsert_albums([make_album(source_id=album) for album in ids])
        await repository.catalog.upsert_artist_album_links(
            [
                make_link(artist_source_id=sid(artist), album_source_id=album, album_group=group)
                for album in ids
            ]
        )

    await walked("a", AlbumGroup.album, 3)
    await walked("a", AlbumGroup.single, 2)
    await walked("a", AlbumGroup.appears_on, 5)
    await walked("b", AlbumGroup.appears_on, 1)

    shape = await repository.queries.catalog_shape(
        [AlbumGroup.album, AlbumGroup.single], page_size=2
    )

    # Two pages and one for the first artist; an empty listing in each group for the other.
    assert (shape.walked_artists, shape.album_edges, shape.listing_requests) == (2, 5, 2 + 1 + 2)


async def test_an_unwalked_catalog_has_no_average(
    repository: SqlAlchemyRepositories,
) -> None:
    """A dash beats a made-up number: the old constant was wrong by 200x."""
    shape = await repository.queries.catalog_shape([AlbumGroup.album], page_size=50)

    assert shape.albums_per_artist is None


async def test_partial_track_preserves_full_fields(
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:

    await repository.catalog.upsert_tracks(
        [make_track(external_ids=ExternalIds(isrc="recording"), popularity=71)]
    )
    partial = to_track(
        SimplifiedTrackSchema.model_validate({"id": TRACK_ID, "name": "Updated"}), sid(ALBUM_ID)
    )
    assert partial is not None
    await repository.catalog.upsert_tracks([partial])
    row = (await session.execute(select(TrackRow))).scalar_one()
    assert row.isrc == "recording"
    assert row.popularity == 71
    assert row.name == "Updated"
    empty = to_track(
        TrackSchema.model_validate({"id": TRACK_ID, "popularity": None, "external_ids": None}),
        sid(ALBUM_ID),
    )
    assert empty is not None
    await repository.catalog.upsert_tracks([empty])
    await session.refresh(row)
    assert row.isrc is None
    assert row.popularity is None


async def test_checkpoint_rolls_back_data_and_counters_together(
    uow_factory: UnitOfWorkFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    task = make_task()
    async with uow_factory() as uow:
        await uow.tasks.save_task(task)
        await uow.commit()

    async def fail_commit(_self: SqlAlchemyUnitOfWork) -> None:
        raise RuntimeError("commit rejected")

    monkeypatch.setattr(SqlAlchemyUnitOfWork, "commit", fail_commit)

    async def write_batch() -> None:
        async with uow_factory(task.id) as uow:
            await uow.catalog.upsert_artists([make_artist()])
            await commit_progress(uow, task, {"artists": 1})

    with pytest.raises(RuntimeError, match="commit rejected"):
        await write_batch()
    assert task.counters == {}
    async with uow_factory() as uow:
        stored = await uow.tasks.get_task(task.id)
        assert stored is not None
        assert stored.counters == {}
        assert await uow.queries.get_artist(sid(ARTIST_ID)) is None


async def test_an_album_counts_as_completed_for_what_was_stored(
    repository: SqlAlchemyRepositories,
) -> None:
    await repository.catalog.upsert_albums([make_album(label="Warp")])
    albums = [sid(ALBUM_ID), sid("never-seen")]
    tracks = AlbumProfile("US", fetch_tracks=True, fetch_full_tracks=False)
    await repository.catalog.mark_albums_completed([sid(ALBUM_ID)], tracks, MARKED_AT)

    async def found(profile: AlbumProfile, since: datetime = MARKED_AT) -> list[str | None]:
        done = await repository.queries.completed_albums(albums, profile, since)
        return [album.label for album in done]

    assert await found(tracks) == ["Warp"]
    assert await found(AlbumProfile("US", fetch_tracks=False)) == ["Warp"]
    assert await found(AlbumProfile("US", fetch_full_tracks=True)) == []
    assert await found(AlbumProfile("GB")) == []
    assert await found(tracks, MARKED_AT + timedelta(seconds=1)) == []
    await repository.catalog.mark_albums_completed(
        [sid(ALBUM_ID)], tracks, MARKED_AT + timedelta(hours=1)
    )
    assert await found(tracks, MARKED_AT + timedelta(seconds=1)) == ["Warp"]
