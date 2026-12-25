"""Replaying stored payloads: the reason raw_payloads exists."""

from collections.abc import Callable
from typing import Any
from uuid import UUID

import pytest

from tests.app.fakes import (
    FakeCatalogRepository,
    FakeUnitOfWork,
)
from uyecat.app.stop import (
    StopController,
    StopReason,
)
from uyecat.domain.errors import (
    ScraperError,
)
from uyecat.domain.harvest import (
    Derived,
)
from uyecat.domain.models import (
    RawPayload,
)
from uyecat.domain.ports import (
    UnitOfWork,
    UnitOfWorkFactory,
)
from uyecat.infra.spotify.decoder import (
    SpotifyPayloadDecoder,
    handler_for,
)
from uyecat_tests.factories import (
    ALBUM_ID,
    ARTIST_ID,
    make_raw_payload,
)
from uyecat_tests.helpers import (
    load_fixture,
)
from uyemanager.app.backfill import (
    BackfillUseCase,
)

Fixture = Callable[[str], dict[str, Any]]


@pytest.fixture
def repository() -> FakeCatalogRepository:
    return FakeCatalogRepository()


@pytest.fixture
def uow_factory(repository: FakeCatalogRepository) -> UnitOfWorkFactory:
    def factory(task_id: UUID | None = None) -> UnitOfWork:
        return FakeUnitOfWork(repository, task_id=task_id)

    return factory


@pytest.fixture
def use_case(uow_factory: UnitOfWorkFactory) -> BackfillUseCase:
    return BackfillUseCase(uow_factory, decoder=SpotifyPayloadDecoder())


def stored(endpoint: str, payload: dict[str, Any]) -> RawPayload:
    return make_raw_payload(endpoint=endpoint, payload=payload)


def saved_track_payload() -> dict[str, Any]:
    item: dict[str, Any] = load_fixture("me_tracks")["items"][0]
    return item


# --- endpoint routing ------------------------------------------------------


@pytest.mark.parametrize(
    "endpoint",
    [
        "/me/tracks",
        "/me/albums",
        "/me/following",
        "/me/playlists",
        "/playlists/abc/items",
        "/playlists/abc",
        "/artists/abc",
        "/albums/abc",
        "/tracks/abc",
    ],
)
def test_every_stored_endpoint_has_a_handler(endpoint: str) -> None:
    assert handler_for(endpoint) is not None


def test_an_unknown_endpoint_has_none() -> None:
    assert handler_for("/me/player/devices") is None


def test_playlist_items_are_not_mistaken_for_the_playlist() -> None:
    assert handler_for("/playlists/abc/items") is not handler_for("/playlists/abc")


# --- what gets recovered ---------------------------------------------------


async def test_a_saved_track_yields_its_album_details(
    use_case: BackfillUseCase, repository: FakeCatalogRepository
) -> None:
    """The gap this exists to close: the album is inside the track payload all along."""
    repository.raw.append(stored("/me/tracks", saved_track_payload()))

    report = await use_case.execute()

    assert report.counters["tracks"] == 1
    assert report.counters["album_details"] == 1
    album = repository.albums[ALBUM_ID]
    assert album.name == "OK Computer"
    assert album.release_date is not None
    assert album.release_date.year == 1997


async def test_a_saved_album_is_recovered_in_full(
    use_case: BackfillUseCase, repository: FakeCatalogRepository
) -> None:
    repository.raw.append(stored("/me/albums", load_fixture("me_albums")["items"][0]))

    await use_case.execute()

    assert repository.albums[ALBUM_ID].label == "XL Recordings"


async def test_a_saved_albums_tracks_come_back_with_it(
    use_case: BackfillUseCase, repository: FakeCatalogRepository
) -> None:
    """The payload carried them all along; the mapper simply used to drop them."""
    repository.raw.append(stored("/me/albums", load_fixture("me_albums")["items"][0]))

    report = await use_case.execute()

    assert report.counters["tracks"] == 2
    assert {track.name for track in repository.tracks.values()} == {"Airbag", "Paranoid Android"}
    assert all(track.album_source_id.value == ALBUM_ID for track in repository.tracks.values())


async def test_a_followed_artist_is_recovered(
    use_case: BackfillUseCase, repository: FakeCatalogRepository
) -> None:
    repository.raw.append(stored("/me/following", load_fixture("artist")))

    await use_case.execute()

    assert repository.artists[ARTIST_ID].name == "Radiohead"


async def test_a_playlist_is_recovered(
    use_case: BackfillUseCase, repository: FakeCatalogRepository
) -> None:
    repository.raw.append(stored("/me/playlists", load_fixture("playlist")))

    await use_case.execute()

    assert repository.playlists["37i9dQZF1DXcBWIGoYBM5M"].name == "On Repeat"


async def test_a_playlist_item_yields_its_track_and_album(
    use_case: BackfillUseCase, repository: FakeCatalogRepository
) -> None:
    repository.raw.append(
        stored("/playlists/abc/items", load_fixture("playlist_items")["items"][0])
    )

    await use_case.execute()

    assert repository.tracks
    assert repository.albums[ALBUM_ID].name == "OK Computer"


# --- safety ----------------------------------------------------------------


async def test_a_stub_does_not_degrade_an_album_already_fetched_in_full(
    use_case: BackfillUseCase, repository: FakeCatalogRepository
) -> None:
    repository.raw.append(stored("/me/albums", load_fixture("me_albums")["items"][0]))
    repository.raw.append(stored("/me/tracks", saved_track_payload()))

    await use_case.execute()

    assert repository.albums[ALBUM_ID].label == "XL Recordings"


async def test_a_dry_run_writes_nothing(
    use_case: BackfillUseCase, repository: FakeCatalogRepository
) -> None:
    repository.raw.append(stored("/me/tracks", saved_track_payload()))

    report = await use_case.execute(dry_run=True)

    assert report.dry_run is True
    assert report.counters["tracks"] == 1
    assert repository.tracks == {}
    assert repository.albums == {}


async def test_an_unknown_endpoint_is_counted_and_skipped(
    use_case: BackfillUseCase, repository: FakeCatalogRepository
) -> None:
    repository.raw.append(stored("/me/player/devices", {"devices": []}))

    report = await use_case.execute()

    assert report.payloads_read == 1
    assert report.payloads_skipped == 1


async def test_no_task_and_no_links_are_created(
    use_case: BackfillUseCase, repository: FakeCatalogRepository
) -> None:
    """A backfill discovers nothing, so provenance must stay as the original task left it."""
    repository.raw.append(stored("/me/tracks", saved_track_payload()))

    await use_case.execute()

    assert repository.tasks == []
    assert repository.entity_links == {}


async def test_running_it_twice_changes_nothing(
    use_case: BackfillUseCase, repository: FakeCatalogRepository
) -> None:
    repository.raw.append(stored("/me/tracks", saved_track_payload()))

    await use_case.execute()
    snapshot = dict(repository.albums)
    await use_case.execute()

    assert repository.albums == snapshot


async def test_nothing_stored_is_a_no_op(use_case: BackfillUseCase) -> None:
    report = await use_case.execute()

    assert report.payloads_read == 0
    assert report.counters == {}


async def test_one_endpoint_can_be_replayed_alone(
    use_case: BackfillUseCase, repository: FakeCatalogRepository
) -> None:
    repository.raw.append(stored("/me/tracks", saved_track_payload()))
    repository.raw.append(stored("/me/following", load_fixture("artist")))

    report = await use_case.execute(endpoint="/me/following")

    assert report.payloads_read == 1
    assert repository.tracks == {}
    assert repository.artists[ARTIST_ID].name == "Radiohead"


async def test_a_track_whose_album_lost_its_id_is_skipped(
    use_case: BackfillUseCase, repository: FakeCatalogRepository
) -> None:
    repository.raw.append(
        stored("/me/tracks", {"track": {"id": "t", "name": "Gone", "album": {"id": None}}})
    )

    report = await use_case.execute()

    assert report.payloads_read == 1
    assert repository.tracks == {}


async def test_album_track_endpoint_recovers_track_not_album(
    use_case: BackfillUseCase, repository: FakeCatalogRepository
) -> None:
    repository.raw.append(stored(f"/albums/{ALBUM_ID}/tracks", {"id": "track", "name": "Track"}))
    await use_case.execute()
    assert repository.tracks["track"].album_source_id.value == ALBUM_ID
    assert "track" not in repository.albums


def test_unknown_nested_album_endpoint_is_not_a_full_album() -> None:
    assert handler_for("/albums/abc/unknown") is None


async def test_late_page_failure_keeps_earlier_page(
    repository: FakeCatalogRepository, uow_factory: UnitOfWorkFactory
) -> None:
    first = load_fixture("artist")
    repository.raw.append(stored("/artists/first", first))
    repository.raw.append(stored("/artists/broken", {"id": "broken", "name": []}))
    use_case = BackfillUseCase(uow_factory, decoder=SpotifyPayloadDecoder(), batch_size=1)
    with pytest.raises(ScraperError, match="invalid payload"):
        await use_case.execute()
    assert first["id"] in repository.artists
    assert "broken" not in repository.artists


class StopOnDecode(SpotifyPayloadDecoder):
    """Asks for a stop while the first page is being read, as Ctrl-C would."""

    def __init__(self, stop: StopController) -> None:
        self._stop = stop

    def decode(self, payload: RawPayload) -> Derived | None:
        self._stop.request(StopReason.interrupted)
        return super().decode(payload)


async def test_a_stop_is_honoured_between_pages(
    repository: FakeCatalogRepository, uow_factory: UnitOfWorkFactory
) -> None:
    for name in ("first", "second"):
        payload = load_fixture("artist") | {"id": name}
        repository.raw.append(stored(f"/artists/{name}", payload))
    stop = StopController()

    report = await BackfillUseCase(
        uow_factory, decoder=StopOnDecode(stop), stop=stop, batch_size=1
    ).execute()

    assert report.stop_reason is StopReason.interrupted
    assert report.as_dict()["stop_reason"] == "interrupted"
    assert report.payloads_read == 1
    assert set(repository.artists) == {"first"}  # the page in hand was finished

    again = await BackfillUseCase(uow_factory, decoder=SpotifyPayloadDecoder()).execute()

    assert again.payloads_read == 2  # from the beginning


async def test_a_stop_that_comes_with_the_last_page_leaves_nothing_undone(
    repository: FakeCatalogRepository, uow_factory: UnitOfWorkFactory
) -> None:
    repository.raw.append(stored("/artists/first", load_fixture("artist")))
    stop = StopController()

    report = await BackfillUseCase(uow_factory, decoder=StopOnDecode(stop), stop=stop).execute()

    assert report.stop_reason is None


async def test_backfill_uses_source_fetch_time(
    repository: FakeCatalogRepository, uow_factory: UnitOfWorkFactory
) -> None:
    raw = stored("/artists/old", load_fixture("artist"))
    repository.raw.append(raw)
    await BackfillUseCase(uow_factory, decoder=SpotifyPayloadDecoder(), batch_size=1).execute()
    assert repository.artists[raw.payload["id"]].fetched_at == raw.fetched_at


async def test_a_playlist_item_under_the_renamed_key_is_replayed(
    use_case: BackfillUseCase, repository: FakeCatalogRepository
) -> None:
    entry = load_fixture("playlist_items")["items"][0]
    entry["item"] = entry.pop("track")
    repository.raw.append(stored("/playlists/abc/items", entry))

    await use_case.execute()

    assert repository.tracks
