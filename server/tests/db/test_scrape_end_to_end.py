"""Full path: mocked Spotify HTTP -> gateway -> use case -> real Postgres."""

from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

import httpx
import pytest
import respx
from pydantic import SecretStr
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from uyecat.app.dto import (
    ScrapeRequest,
)
from uyecat.app.scrape_artist import (
    ScrapeArtistUseCase,
)
from uyecat.domain.models import (
    AlbumGroup,
    EntityType,
    TaskStatus,
)
from uyecat.domain.ports import (
    UnitOfWorkFactory,
)
from uyecat.infra.http.ratelimit import (
    AsyncTokenBucket,
)
from uyecat.infra.spotify.client import (
    SpotifyHttpClient,
)
from uyecat.infra.spotify.gateway import (
    SpotifyCatalogGateway,
)
from uyecat.infra.spotify.refs import (
    parse_artist_ref,
)
from uyecat_tests.helpers import (
    load_fixture,
    make_api_settings,
)
from uyecat_tests.spotify.conftest import (
    BASE_URL,
    StubTokenProvider,
)
from uyemanager.infra.db.models import (
    AlbumArtistRow,
    ArtistExternalIdRow,
    ArtistRow,
    RawPayloadRow,
    TaskEntityRow,
    TaskRow,
    TrackArtistRow,
    TrackRow,
)

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

ARTIST_ID = "4Z8W4fKeB5YxbusRsdQVPb"
ALBUM_ID = "6dVIqQ8qmQ5GBnJ9shOYGE"
COMPILATION_ID = "0000000000000000000009"
TRACK_IDS = ("0000000000000000000101", "0000000000000000000102")
GUEST_ID = "0000000000000000000003"


def mock_catalog() -> None:
    """Route every endpoint the scrape touches to a recorded payload."""
    respx.get(f"{BASE_URL}/artists/{ARTIST_ID}").mock(
        return_value=httpx.Response(200, json=load_fixture("artist"))
    )
    respx.get(f"{BASE_URL}/artists/{ARTIST_ID}/albums").mock(
        return_value=httpx.Response(200, json=load_fixture("artist_albums_page"))
    )
    respx.get(f"{BASE_URL}/albums/{ALBUM_ID}").mock(
        return_value=httpx.Response(200, json=load_fixture("album"))
    )
    # The compilation the artist only appears on is no longer available.
    respx.get(f"{BASE_URL}/albums/{COMPILATION_ID}").mock(
        return_value=httpx.Response(404, json={"error": {"message": "not found"}})
    )
    respx.get(f"{BASE_URL}/albums/{ALBUM_ID}/tracks").mock(
        return_value=httpx.Response(200, json=load_fixture("album_tracks_page"))
    )
    for track_id in TRACK_IDS:
        respx.get(f"{BASE_URL}/tracks/{track_id}").mock(
            return_value=httpx.Response(200, json=load_fixture(f"track_{track_id}"))
        )


@pytest.fixture
async def use_case(
    uow_factory: UnitOfWorkFactory,
) -> AsyncIterator[ScrapeArtistUseCase]:
    settings = make_api_settings(client_id="id", client_secret=SecretStr("secret"), max_retries=1)
    async with httpx.AsyncClient() as http:
        client = SpotifyHttpClient(
            http, StubTokenProvider(), settings, bucket=AsyncTokenBucket(1000.0)
        )
        gateway = SpotifyCatalogGateway(client, market="US", allow_deprecated=False)
        yield ScrapeArtistUseCase(gateway, uow_factory, parse_reference=parse_artist_ref)


def request() -> ScrapeRequest:
    return ScrapeRequest(
        reference=ARTIST_ID,
        market="US",
        include_groups=(AlbumGroup.album, AlbumGroup.appears_on),
    )


async def count(session: AsyncSession, model: type[Any]) -> int:
    return (await session.execute(select(func.count()).select_from(model))).scalar_one()


@respx.mock
async def test_the_scrape_lands_in_postgres(
    use_case: ScrapeArtistUseCase, session: AsyncSession
) -> None:
    mock_catalog()

    report = await use_case.execute(request())

    assert report.status is TaskStatus.partial  # one release 404s
    assert report.counters["albums"] == 1
    assert report.attempt_counters["albums_missing"] == 1
    assert report.counters["tracks"] == 2

    artist = await _artist(session, ARTIST_ID)
    assert artist is not None
    assert artist.name == "Radiohead"
    assert artist.is_stub is False
    assert await count(session, TrackRow) == 2


@respx.mock
async def test_isrc_is_captured_from_the_full_track_payload(
    use_case: ScrapeArtistUseCase, session: AsyncSession
) -> None:
    mock_catalog()

    await use_case.execute(request())

    rows = (await session.execute(select(TrackRow.isrc).order_by(TrackRow.track_number))).scalars()
    assert list(rows) == ["GBAYE9700001", "GBAYE9700002"]


@respx.mock
async def test_collaborators_land_as_placeholder_rows(
    use_case: ScrapeArtistUseCase, session: AsyncSession
) -> None:
    mock_catalog()

    await use_case.execute(request())

    guest = await _artist(session, GUEST_ID)
    assert guest is not None
    assert guest.is_stub is True
    assert guest.name == "Guest Player"
    assert await count(session, TrackArtistRow) == 3
    assert await count(session, AlbumArtistRow) == 1


@respx.mock
async def test_raw_payloads_are_kept_for_every_entity(
    use_case: ScrapeArtistUseCase, session: AsyncSession
) -> None:
    mock_catalog()

    await use_case.execute(request())

    kinds = (await session.execute(select(RawPayloadRow.entity_type))).scalars().all()
    assert {kind.value for kind in kinds} == {"artist", "album", "track"}


@respx.mock
async def test_re_running_the_scrape_does_not_duplicate_anything(
    use_case: ScrapeArtistUseCase, session: AsyncSession
) -> None:
    mock_catalog()

    await use_case.execute(request())
    before = {
        "artists": await count(session, ArtistRow),
        "tracks": await count(session, TrackRow),
        "track_artists": await count(session, TrackArtistRow),
        "raw": await count(session, RawPayloadRow),
    }
    await use_case.execute(request())
    session.expire_all()

    assert before == {
        "artists": await count(session, ArtistRow),
        "tracks": await count(session, TrackRow),
        "track_artists": await count(session, TrackArtistRow),
        "raw": await count(session, RawPayloadRow),
    }


@respx.mock
async def test_every_entity_is_linked_to_the_task_that_found_it(
    use_case: ScrapeArtistUseCase, session: AsyncSession
) -> None:
    mock_catalog()

    report = await use_case.execute(request())

    stmt = (
        select(TaskEntityRow.entity_type, func.count())
        .where(TaskEntityRow.task_id == report.task_id)
        .group_by(TaskEntityRow.entity_type)
    )
    counts = {kind.value: total for kind, total in (await session.execute(stmt)).all()}

    assert counts["album"] == 1
    assert counts["track"] == 2
    # The target artist plus the collaborator credited on a track.
    assert counts["artist"] == 2


@respx.mock
async def test_a_second_task_adds_links_without_erasing_the_first(
    use_case: ScrapeArtistUseCase, session: AsyncSession
) -> None:
    mock_catalog()

    first = await use_case.execute(request())
    first_links = await _links_of(session, first.task_id)
    assert first_links

    second = await use_case.execute(request())
    session.expire_all()
    artist_pk = (await _artist(session, ARTIST_ID)).id

    assert second.task_id != first.task_id
    assert await _links_of(session, first.task_id) == first_links
    assert await _links_of(session, second.task_id) == first_links

    tasks = (
        await session.execute(
            select(func.count(func.distinct(TaskEntityRow.task_id))).where(
                TaskEntityRow.entity_type == EntityType.artist,
                TaskEntityRow.entity_id == artist_pk,
            )
        )
    ).scalar_one()
    assert tasks == 2


@respx.mock
async def test_deleting_a_task_removes_only_its_own_links(
    use_case: ScrapeArtistUseCase, session: AsyncSession
) -> None:
    mock_catalog()
    first = await use_case.execute(request())
    second = await use_case.execute(request())

    await session.execute(delete(TaskRow).where(TaskRow.id == first.task_id))
    await session.commit()

    assert await _links_of(session, first.task_id) == set()
    assert await _links_of(session, second.task_id)
    # The entities themselves survive: links are provenance, not ownership.
    assert await count(session, TrackRow) == 2


async def _links_of(session: AsyncSession, task_id: UUID) -> set[tuple[str, str]]:
    stmt = select(TaskEntityRow.entity_type, TaskEntityRow.entity_id).where(
        TaskEntityRow.task_id == task_id
    )
    return {(kind.value, entity_id) for kind, entity_id in (await session.execute(stmt)).all()}


async def _artist(session: AsyncSession, external_id: str) -> ArtistRow:
    """Look an artist up by its Spotify id, the way a human would."""
    stmt = (
        select(ArtistRow)
        .join(ArtistExternalIdRow, ArtistExternalIdRow.artist_id == ArtistRow.id)
        .where(ArtistExternalIdRow.external_id == external_id)
    )
    return (await session.execute(stmt)).scalars().one()
