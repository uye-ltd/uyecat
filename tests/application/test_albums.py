"""Where an album's tracks come from, and what that costs."""

from collections import Counter

import pytest

from spotify_scraper.application.albums import AlbumFetcher
from spotify_scraper.domain.models import Album
from tests.application.fakes import FakeGateway
from tests.db.factories import ALBUM_ID, GUEST_ID, TRACK_ID, make_album, make_track, sid


def complete(tracks_total: int = 1) -> Album:
    """Build a full album payload whose single page of tracks is all of them."""
    return make_album(tracks=(make_track(),), tracks_total=tracks_total)


@pytest.fixture
def gateway() -> FakeGateway:
    return FakeGateway(
        albums={ALBUM_ID: complete()},
        album_tracks={ALBUM_ID: [make_track(source_id=sid(GUEST_ID))]},
    )


async def fetch(gateway: FakeGateway, **kwargs: bool) -> tuple[list[str], Counter[str]]:
    counters: Counter[str] = Counter()
    batch = await AlbumFetcher(gateway, **kwargs).fetch([ALBUM_ID], counters)
    return [track.source_id.value for track in batch.tracks], counters


# --- taking what the album already brought ----------------------------------


async def test_a_complete_album_is_not_asked_for_its_tracks(gateway: FakeGateway) -> None:
    """They arrived inside the album payload; asking again buys the same objects twice."""
    tracks, counters = await fetch(gateway, fetch_full_tracks=False)

    assert gateway.album_track_calls == []
    assert tracks == [TRACK_ID]
    assert counters["tracks"] == 1


async def test_an_album_longer_than_its_page_is_paged(gateway: FakeGateway) -> None:
    gateway.albums = {ALBUM_ID: complete(tracks_total=2)}

    tracks, _ = await fetch(gateway, fetch_full_tracks=False)

    assert gateway.album_track_calls == [ALBUM_ID]
    assert tracks == [GUEST_ID]


async def test_an_album_that_reports_no_total_is_paged(gateway: FakeGateway) -> None:
    """A simplified album lists no tracks at all, so there is nothing to take."""
    gateway.albums = {ALBUM_ID: make_album(tracks=(), tracks_total=None)}

    tracks, _ = await fetch(gateway, fetch_full_tracks=False)

    assert gateway.album_track_calls == [ALBUM_ID]
    assert tracks == [GUEST_ID]


async def test_inline_tracks_carry_no_payload_of_their_own(gateway: FakeGateway) -> None:
    """The album's stored response already contains them — that is what backfill reads."""
    counters: Counter[str] = Counter()

    batch = await AlbumFetcher(gateway, fetch_full_tracks=False).fetch([ALBUM_ID], counters)

    assert [payload.endpoint for payload in batch.raw] == [f"/albums/{ALBUM_ID}"]


# --- the per-track fetch ----------------------------------------------------


async def test_full_tracks_are_still_fetched_when_asked(gateway: FakeGateway) -> None:
    gateway.full_tracks = {TRACK_ID: make_track(popularity=61)}

    tracks, _ = await fetch(gateway, fetch_full_tracks=True)

    assert gateway.track_batches == [[TRACK_ID]]
    assert tracks == [TRACK_ID]


async def test_a_track_the_full_fetch_drops_keeps_its_simplified_form(
    gateway: FakeGateway,
) -> None:
    """Counted as missing, but not lost: the simplified copy is still worth storing."""
    gateway.full_tracks = {}
    counters: Counter[str] = Counter()

    batch = await AlbumFetcher(gateway, fetch_full_tracks=True).fetch([ALBUM_ID], counters)

    assert counters["tracks_missing"] == 1
    assert [track.source_id.value for track in batch.tracks] == [TRACK_ID]


async def test_tracks_can_be_skipped_entirely(gateway: FakeGateway) -> None:
    tracks, counters = await fetch(gateway, fetch_tracks=False)

    assert tracks == []
    assert gateway.album_track_calls == []
    assert gateway.track_batches == []
    assert counters["albums"] == 1


async def test_a_missing_album_is_counted(gateway: FakeGateway) -> None:
    counters: Counter[str] = Counter()

    await AlbumFetcher(gateway).fetch([ALBUM_ID, "nope"], counters)

    assert counters["albums_missing"] == 1
