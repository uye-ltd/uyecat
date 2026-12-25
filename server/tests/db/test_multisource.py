"""The point of surrogate keys: one entity, several providers."""

import pytest
from sqlalchemy import delete, func, insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from uyecat.domain.models import (
    DataSource,
    EntityType,
    SourceId,
)
from uyecat_tests.factories import (
    ARTIST_ID,
    make_album,
    make_artist,
    make_link,
    make_raw_payload,
    sid,
)
from uyemanager.infra.db.identity import (
    IdentityResolver,
)
from uyemanager.infra.db.models import (
    ArtistExternalIdRow,
    ArtistRow,
    RawPayloadRow,
)
from uyemanager.infra.db.repository_set import (
    SqlAlchemyRepositories,
)

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

MUSICBRAINZ = "a74b1b7f-71a5-4011-9441-d0b5e4122711"


async def count(session: AsyncSession, model: type[object]) -> int:
    return (await session.execute(select(func.count()).select_from(model))).scalar_one()


async def test_one_artist_can_carry_ids_from_two_providers(
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:
    await repository.catalog.upsert_artists([make_artist()])
    artist = await repository.queries.get_artist(sid(ARTIST_ID))
    assert artist is not None

    # What a second source will do once matching exists.
    await session.execute(
        insert(ArtistExternalIdRow).values(
            artist_id=artist.id,
            source=DataSource.musicbrainz,
            external_id=MUSICBRAINZ,
        )
    )

    assert await count(session, ArtistRow) == 1
    assert await count(session, ArtistExternalIdRow) == 2


async def test_an_entity_cannot_have_two_ids_at_one_source(
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:
    await repository.catalog.upsert_artists([make_artist()])
    artist = await repository.queries.get_artist(sid(ARTIST_ID))
    assert artist is not None

    with pytest.raises(IntegrityError):
        await session.execute(
            insert(ArtistExternalIdRow).values(
                artist_id=artist.id,
                source=DataSource.spotify,
                external_id="a-second-spotify-id",
            )
        )


async def test_one_provider_id_maps_to_one_entity(
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:
    await repository.catalog.upsert_artists([make_artist()])

    with pytest.raises(IntegrityError):
        await session.execute(
            insert(ArtistExternalIdRow).values(
                artist_id=999_999,
                source=DataSource.spotify,
                external_id=ARTIST_ID,
            )
        )


async def test_deleting_an_entity_takes_its_provider_ids(
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:
    await repository.catalog.upsert_artists([make_artist()])
    artist = await repository.queries.get_artist(sid(ARTIST_ID))
    assert artist is not None

    await session.execute(delete(ArtistRow).where(ArtistRow.id == artist.id))

    assert await count(session, ArtistExternalIdRow) == 0


async def test_internal_ids_are_stable_across_rescrapes(
    repository: SqlAlchemyRepositories,
) -> None:
    await repository.catalog.upsert_artists([make_artist()])
    first = await repository.queries.get_artist(sid(ARTIST_ID))

    await repository.catalog.upsert_artists([make_artist(name="Radiohead (remaster)")])
    second = await repository.queries.get_artist(sid(ARTIST_ID))

    assert first is not None
    assert second is not None
    assert first.id == second.id
    assert second.name == "Radiohead (remaster)"


async def test_the_same_value_at_two_sources_is_two_entities(
    session: AsyncSession,
) -> None:
    """Provider ids are only unique within their provider."""
    resolver = IdentityResolver(session)
    shared = "shared-value"

    spotify = await resolver.resolve_one(
        EntityType.artist, SourceId(value=shared, source=DataSource.spotify)
    )
    musicbrainz = await resolver.resolve_one(
        EntityType.artist, SourceId(value=shared, source=DataSource.musicbrainz)
    )

    assert spotify != musicbrainz
    assert await count(session, ArtistRow) == 2


async def test_a_mixed_source_batch_keeps_identical_values_distinct(
    session: AsyncSession,
) -> None:
    resolver = IdentityResolver(session)
    spotify = SourceId(value="shared", source=DataSource.spotify)
    musicbrainz = SourceId(value="shared", source=DataSource.musicbrainz)

    resolved = await resolver.resolve(EntityType.artist, [spotify, musicbrainz])

    assert len(resolved) == 2
    assert resolved[spotify.key] != resolved[musicbrainz.key]
    assert await count(session, ArtistExternalIdRow) == 2
    assert await resolver.resolve(EntityType.artist, [musicbrainz, spotify]) == resolved


async def test_raw_payloads_with_identical_ids_keep_their_source(
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:
    spotify = SourceId(value="shared", source=DataSource.spotify)
    musicbrainz = SourceId(value="shared", source=DataSource.musicbrainz)
    await repository.payloads.upsert_raw_payloads(
        [
            make_raw_payload(entity_source_id=spotify, payload={"name": "Spotify"}),
            make_raw_payload(entity_source_id=musicbrainz, payload={"name": "MusicBrainz"}),
        ]
    )

    rows = (await session.execute(select(RawPayloadRow))).scalars().all()
    assert len(rows) == 2
    assert {row.source: row.payload["name"] for row in rows} == {
        DataSource.spotify: "Spotify",
        DataSource.musicbrainz: "MusicBrainz",
    }
    page = await repository.payloads.raw_payload_page(
        after=None,
        through_id=await repository.payloads.max_raw_payload_id(),
        endpoint=None,
        limit=10,
    )
    assert {item.entity_source_id.key for item in page} == {
        spotify.key,
        musicbrainz.key,
    }


async def test_release_lookup_requires_ids_from_the_requested_source(
    repository: SqlAlchemyRepositories, session: AsyncSession
) -> None:
    await repository.catalog.upsert_artists([make_artist()])
    await repository.catalog.upsert_albums([make_album()])
    await repository.catalog.upsert_artist_album_links([make_link()])
    artist = await repository.queries.get_artist(sid(ARTIST_ID))
    assert artist is not None
    assert artist.id is not None
    await session.execute(
        insert(ArtistExternalIdRow).values(
            artist_id=artist.id, source=DataSource.musicbrainz, external_id=MUSICBRAINZ
        )
    )

    assert len(await repository.queries.artist_releases(artist.id)) == 1
    assert await repository.queries.artist_releases(artist.id, DataSource.musicbrainz) == []
