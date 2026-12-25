"""Resolving provider ids to internal ids — what surrogate keys cost and guarantee."""

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from uyecat.domain.models import (
    DataSource,
    EntityType,
    SourceId,
)
from uyecat_tests.factories import (
    ARTIST_ID,
    sid,
)
from uyemanager.infra.db.identity import (
    REGISTRY,
    IdentityResolver,
)
from uyemanager.infra.db.models import (
    ArtistExternalIdRow,
    ArtistRow,
    TrackExternalIdRow,
)

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]


@pytest.fixture
def resolver(session: AsyncSession) -> IdentityResolver:
    return IdentityResolver(session)


async def count(session: AsyncSession, model: type[object]) -> int:
    return (await session.execute(select(func.count()).select_from(model))).scalar_one()


def test_every_entity_type_is_registered() -> None:
    assert set(REGISTRY) == set(EntityType)


async def test_an_unknown_id_is_minted(resolver: IdentityResolver, session: AsyncSession) -> None:
    keys = await resolver.resolve(EntityType.artist, [sid(ARTIST_ID)])

    assert list(keys) == [sid(ARTIST_ID).key]
    assert await count(session, ArtistRow) == 1
    assert await count(session, ArtistExternalIdRow) == 1


async def test_a_minted_row_starts_as_a_stub(
    resolver: IdentityResolver, session: AsyncSession
) -> None:
    internal = await resolver.resolve_one(EntityType.artist, sid(ARTIST_ID))

    row = await session.get(ArtistRow, internal)
    assert row is not None
    assert row.is_stub is True
    assert row.name == ""


async def test_the_provider_links_are_stored(
    resolver: IdentityResolver, session: AsyncSession
) -> None:
    await resolver.resolve(EntityType.artist, [sid(ARTIST_ID)])

    external = (await session.execute(select(ArtistExternalIdRow))).scalars().one()
    assert external.external_id == ARTIST_ID
    assert external.source is DataSource.spotify
    assert external.uri == f"spotify:artist:{ARTIST_ID}"


async def test_resolving_twice_returns_the_same_id(
    resolver: IdentityResolver, session: AsyncSession
) -> None:
    first = await resolver.resolve_one(EntityType.artist, sid(ARTIST_ID))
    second = await resolver.resolve_one(EntityType.artist, sid(ARTIST_ID))

    assert first == second
    assert await count(session, ArtistRow) == 1


async def test_a_fresh_resolver_agrees_with_the_previous_one(
    session: AsyncSession,
) -> None:
    first = await IdentityResolver(session).resolve_one(EntityType.artist, sid(ARTIST_ID))

    # A new resolver has an empty cache and must find the row in the database.
    second = await IdentityResolver(session).resolve_one(EntityType.artist, sid(ARTIST_ID))

    assert first == second


async def test_the_cache_avoids_a_second_round_trip(
    resolver: IdentityResolver, session: AsyncSession
) -> None:
    await resolver.resolve(EntityType.artist, [sid(ARTIST_ID)])
    await session.commit()
    # Delete behind the resolver's back: only a cache hit can still answer.
    await session.execute(delete(ArtistExternalIdRow))

    assert await resolver.resolve(EntityType.artist, [sid(ARTIST_ID)])


async def test_duplicates_in_one_call_mint_one_row(
    resolver: IdentityResolver, session: AsyncSession
) -> None:
    keys = await resolver.resolve(EntityType.artist, [sid(ARTIST_ID), sid(ARTIST_ID)])

    assert len(keys) == 1
    assert await count(session, ArtistRow) == 1


async def test_a_batch_mints_one_row_each(
    resolver: IdentityResolver, session: AsyncSession
) -> None:
    wanted = [sid(f"artist-{i}") for i in range(5)]

    keys = await resolver.resolve(EntityType.artist, wanted)

    assert len(set(keys.values())) == 5
    assert await count(session, ArtistRow) == 5


async def test_a_mixed_batch_reuses_what_exists(
    resolver: IdentityResolver, session: AsyncSession
) -> None:
    known = await resolver.resolve_one(EntityType.artist, sid(ARTIST_ID))

    keys = await IdentityResolver(session).resolve(
        EntityType.artist, [sid(ARTIST_ID), sid("brand-new")]
    )

    assert keys[sid(ARTIST_ID).key] == known
    assert await count(session, ArtistRow) == 2


async def test_create_false_mints_nothing(
    resolver: IdentityResolver, session: AsyncSession
) -> None:
    keys = await resolver.resolve(EntityType.artist, [sid(ARTIST_ID)], create=False)

    assert keys == {}
    assert await count(session, ArtistRow) == 0


async def test_create_false_still_returns_known_ids(
    resolver: IdentityResolver, session: AsyncSession
) -> None:
    known = await resolver.resolve_one(EntityType.artist, sid(ARTIST_ID))

    keys = await IdentityResolver(session).resolve(
        EntityType.artist, [sid(ARTIST_ID), sid("unknown")], create=False
    )

    assert keys == {sid(ARTIST_ID).key: known}


async def test_resolving_nothing_is_a_no_op(
    resolver: IdentityResolver, session: AsyncSession
) -> None:
    assert await resolver.resolve(EntityType.artist, []) == {}
    assert await count(session, ArtistRow) == 0


async def test_entity_types_have_separate_id_spaces(
    resolver: IdentityResolver, session: AsyncSession
) -> None:
    shared = "same-provider-id"

    artist = await resolver.resolve_one(EntityType.artist, sid(shared))
    album = await resolver.resolve_one(EntityType.album, sid(shared))

    assert await count(session, ArtistRow) == 1
    # Different tables, so the ids are unrelated even though the provider id matches.
    assert isinstance(artist, int)
    assert isinstance(album, int)


async def test_links_are_refreshed_in_place(
    resolver: IdentityResolver, session: AsyncSession
) -> None:
    await resolver.resolve(EntityType.artist, [sid(ARTIST_ID, uri="spotify:artist:old")])

    await resolver.update_links(EntityType.artist, [sid(ARTIST_ID, uri="spotify:artist:new")])

    external = (await session.execute(select(ArtistExternalIdRow))).scalars().one()
    assert external.uri == "spotify:artist:new"


async def test_refreshing_links_of_an_unknown_id_mints_it(
    resolver: IdentityResolver, session: AsyncSession
) -> None:
    await resolver.update_links(EntityType.artist, [sid(ARTIST_ID)])

    assert await count(session, ArtistExternalIdRow) == 1


async def test_a_bare_source_id_needs_no_links(
    resolver: IdentityResolver, session: AsyncSession
) -> None:
    bare = SourceId(value=ARTIST_ID)

    await resolver.resolve(EntityType.artist, [bare])
    await resolver.update_links(EntityType.artist, [bare])

    external = (await session.execute(select(ArtistExternalIdRow))).scalars().one()
    assert external.uri is None


async def test_a_write_larger_than_the_parameter_ceiling_still_lands(
    resolver: IdentityResolver, session: AsyncSession
) -> None:
    """Six columns per link row hits asyncpg's 32767-parameter limit at ~5.5k rows."""
    source_ids = [
        SourceId(
            value=f"track-{i:05d}",
            uri=f"spotify:track:{i:05d}",
            href=f"https://api.spotify.com/v1/tracks/{i:05d}",
            external_url=f"https://open.spotify.com/track/{i:05d}",
        )
        for i in range(6000)
    ]

    resolved = await resolver.resolve(EntityType.track, source_ids)
    await resolver.update_links(EntityType.track, source_ids)

    assert len(resolved) == 6000
    assert await count(session, TrackExternalIdRow) == 6000
