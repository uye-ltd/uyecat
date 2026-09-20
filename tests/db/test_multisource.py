"""The point of surrogate keys: one entity, several providers."""

import pytest
from sqlalchemy import delete, func, insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from spotify_scraper.domain.models import DataSource, EntityType, SourceId
from spotify_scraper.infrastructure.db.identity import IdentityResolver
from spotify_scraper.infrastructure.db.models import ArtistExternalIdRow, ArtistRow
from spotify_scraper.infrastructure.db.repositories import SqlAlchemyCatalogRepository
from tests.db.factories import ARTIST_ID, make_artist, sid

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

MUSICBRAINZ = "a74b1b7f-71a5-4011-9441-d0b5e4122711"


async def count(session: AsyncSession, model: type[object]) -> int:
    return (await session.execute(select(func.count()).select_from(model))).scalar_one()


async def test_one_artist_can_carry_ids_from_two_providers(
    repository: SqlAlchemyCatalogRepository, session: AsyncSession
) -> None:
    await repository.upsert_artists([make_artist()])
    artist = await repository.get_artist(sid(ARTIST_ID))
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
    repository: SqlAlchemyCatalogRepository, session: AsyncSession
) -> None:
    await repository.upsert_artists([make_artist()])
    artist = await repository.get_artist(sid(ARTIST_ID))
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
    repository: SqlAlchemyCatalogRepository, session: AsyncSession
) -> None:
    await repository.upsert_artists([make_artist()])

    with pytest.raises(IntegrityError):
        await session.execute(
            insert(ArtistExternalIdRow).values(
                artist_id=999_999,
                source=DataSource.spotify,
                external_id=ARTIST_ID,
            )
        )


async def test_deleting_an_entity_takes_its_provider_ids(
    repository: SqlAlchemyCatalogRepository, session: AsyncSession
) -> None:
    await repository.upsert_artists([make_artist()])
    artist = await repository.get_artist(sid(ARTIST_ID))
    assert artist is not None

    await session.execute(delete(ArtistRow).where(ArtistRow.id == artist.id))

    assert await count(session, ArtistExternalIdRow) == 0


async def test_internal_ids_are_stable_across_rescrapes(
    repository: SqlAlchemyCatalogRepository,
) -> None:
    await repository.upsert_artists([make_artist()])
    first = await repository.get_artist(sid(ARTIST_ID))

    await repository.upsert_artists([make_artist(name="Radiohead (remaster)")])
    second = await repository.get_artist(sid(ARTIST_ID))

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
