"""Where an album's tracks come from, and what that costs."""

from collections import Counter
from collections.abc import Sequence

import pytest

from uyecat.app.albums import (
    AlbumBatch,
    AlbumFetcher,
    FailureStreak,
)
from uyecat.app.stop import (
    MAX_CONSECUTIVE_FAILURES,
)
from uyecat.domain.errors import (
    CatalogUnavailableError,
    NotAuthorizedError,
    ScraperError,
)
from uyecat.domain.models import (
    Album,
    Fetched,
    Track,
)
from uyecat_tests.factories import (
    ALBUM_ID,
    GUEST_ID,
    TRACK_ID,
    make_album,
    make_quota_error,
    make_track,
    sid,
)
from uyecat_tests.fakes import (
    FakeGateway,
)

OTHER_ALBUM_ID = "6dVIqQ8qmQ5GBnJ9shOYGF"


def complete(tracks_total: int = 1) -> Album:
    """Build a full album payload whose single page of tracks is all of them."""
    return make_album(tracks=(make_track(),), tracks_total=tracks_total)


@pytest.fixture
def gateway() -> FakeGateway:
    return FakeGateway(
        albums={ALBUM_ID: complete()},
        album_tracks={ALBUM_ID: [make_track(source_id=sid(GUEST_ID))]},
    )


async def fetch(
    gateway: FakeGateway, *, fetch_tracks: bool = True, fetch_full_tracks: bool = True
) -> tuple[list[str], Counter[str]]:
    fetcher = AlbumFetcher(gateway, fetch_tracks=fetch_tracks, fetch_full_tracks=fetch_full_tracks)
    batch = await fetcher.fetch([ALBUM_ID])
    return [track.source_id.value for track in batch.tracks], batch.counters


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


async def test_tracks_the_listing_did_not_return_are_counted(gateway: FakeGateway) -> None:
    gateway.albums = {ALBUM_ID: complete(tracks_total=3)}

    tracks, counters = await fetch(gateway, fetch_full_tracks=False)

    assert tracks == [GUEST_ID]
    assert counters["tracks_missing"] == 2


async def test_inline_tracks_carry_no_payload_of_their_own(gateway: FakeGateway) -> None:
    """The album's stored response already contains them — that is what backfill reads."""
    batch = await AlbumFetcher(gateway, fetch_full_tracks=False).fetch([ALBUM_ID])

    assert [payload.endpoint for payload in batch.raw] == [f"/albums/{ALBUM_ID}"]


# --- the per-track fetch ----------------------------------------------------


async def test_full_tracks_are_still_fetched_when_asked(gateway: FakeGateway) -> None:
    gateway.full_tracks = {TRACK_ID: make_track(popularity=61)}

    tracks, _ = await fetch(gateway, fetch_full_tracks=True)

    assert gateway.track_batches == [[TRACK_ID]]
    assert tracks == [TRACK_ID]


async def test_the_tracks_of_a_whole_batch_are_asked_for_together(gateway: FakeGateway) -> None:
    """The endpoint takes 50 ids, and one album rarely has that many."""
    other = sid(OTHER_ALBUM_ID)
    second = make_track(source_id=sid(GUEST_ID), album_source_id=other)
    gateway.albums[OTHER_ALBUM_ID] = make_album(source_id=other, tracks=(second,), tracks_total=1)
    gateway.full_tracks = {TRACK_ID: make_track(popularity=61), GUEST_ID: second}

    batch = await AlbumFetcher(gateway).fetch([ALBUM_ID, OTHER_ALBUM_ID])

    assert gateway.track_batches == [[TRACK_ID, GUEST_ID]]
    assert [(track.source_id.value, track.album_source_id) for track in batch.tracks] == [
        (TRACK_ID, sid(ALBUM_ID)),
        (GUEST_ID, other),
    ]


async def test_a_track_the_full_fetch_drops_keeps_its_simplified_form(
    gateway: FakeGateway,
) -> None:
    """Counted as missing, but not lost: the simplified copy is still worth storing."""
    gateway.full_tracks = {}

    batch = await AlbumFetcher(gateway, fetch_full_tracks=True).fetch([ALBUM_ID])

    assert batch.counters["tracks_missing"] == 1
    assert [track.source_id.value for track in batch.tracks] == [TRACK_ID]


async def test_tracks_can_be_skipped_entirely(gateway: FakeGateway) -> None:
    tracks, counters = await fetch(gateway, fetch_tracks=False)

    assert tracks == []
    assert gateway.album_track_calls == []
    assert gateway.track_batches == []
    assert counters["albums"] == 1


async def test_a_missing_album_is_counted(gateway: FakeGateway) -> None:

    batch = await AlbumFetcher(gateway).fetch([ALBUM_ID, "nope"])

    assert batch.counters["albums_missing"] == 1


# --- an album that cannot be read -------------------------------------------


def shelf(gateway: FakeGateway, size: int) -> list[str]:
    """Give the gateway that many albums, each with one track of its own inline."""
    ids = [f"album-{index}" for index in range(size)]
    gateway.albums = {
        value: make_album(
            source_id=sid(value),
            tracks=(make_track(source_id=sid(f"track-{value}"), album_source_id=sid(value)),),
            tracks_total=1,
        )
        for value in ids
    }
    return ids


def stored(batch: AlbumBatch) -> list[str]:
    return [album.source_id.value for album in batch.albums]


async def test_one_unreadable_album_does_not_take_its_batch_with_it(gateway: FakeGateway) -> None:
    ids = shelf(gateway, 3)
    gateway.album_failures = {ids[1]: CatalogUnavailableError("502")}

    batch = await AlbumFetcher(gateway, fetch_full_tracks=False).fetch(ids)

    assert stored(batch) == [ids[0], ids[2]]
    assert [track.album_source_id.value for track in batch.tracks] == [ids[0], ids[2]]
    assert len(batch.raw) == 2
    assert batch.counters == {"albums": 2, "albums_missing": 0, "tracks": 2, "albums_failed": 1}
    assert gateway.album_batches == [ids, *([value] for value in ids)]


async def test_a_failing_track_list_fails_its_own_album_only(gateway: FakeGateway) -> None:
    ids = shelf(gateway, 2)
    gateway.albums[ids[0]] = make_album(source_id=sid(ids[0]), tracks=(), tracks_total=60)
    gateway.album_track_failures = {ids[0]: CatalogUnavailableError("502")}

    batch = await AlbumFetcher(gateway, fetch_full_tracks=False).fetch(ids)

    assert stored(batch) == [ids[1]]
    assert batch.counters["albums_failed"] == 1
    assert len(batch.raw) == 1


async def test_a_failing_full_track_read_fails_its_own_album_only(
    gateway: FakeGateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Storing the simplified tracks would mark as complete an album whose ISRCs were not read."""
    ids = shelf(gateway, 2)
    serve = gateway.get_tracks

    async def refuse_one(track_ids: Sequence[str]) -> list[Fetched[Track]]:
        if f"track-{ids[0]}" in track_ids:
            raise CatalogUnavailableError("502")
        return await serve(track_ids)

    monkeypatch.setattr(gateway, "get_tracks", refuse_one)

    batch = await AlbumFetcher(gateway).fetch(ids)

    assert stored(batch) == [ids[1]]
    assert batch.counters["albums_failed"] == 1


async def test_failures_in_a_row_are_a_general_fault(gateway: FakeGateway) -> None:
    ids = shelf(gateway, MAX_CONSECUTIVE_FAILURES + 3)
    gateway.album_failures = {
        value: CatalogUnavailableError(f"502 {value}")
        for value in ids[1 : 1 + MAX_CONSECUTIVE_FAILURES]
    }

    with pytest.raises(CatalogUnavailableError, match=ids[MAX_CONSECUTIVE_FAILURES]):
        await AlbumFetcher(gateway, fetch_full_tracks=False).fetch(ids)

    assert gateway.album_batches[1:] == [[value] for value in ids[: MAX_CONSECUTIVE_FAILURES + 1]]


async def test_failures_with_a_good_album_between_them_are_not(gateway: FakeGateway) -> None:
    ids = shelf(gateway, 2 * MAX_CONSECUTIVE_FAILURES - 1)
    good = ids[MAX_CONSECUTIVE_FAILURES - 1]
    gateway.album_failures = {
        value: CatalogUnavailableError("502") for value in ids if value != good
    }

    batch = await AlbumFetcher(gateway, fetch_full_tracks=False).fetch(ids)

    assert stored(batch) == [good]
    assert batch.counters["albums_failed"] == len(ids) - 1


async def test_the_streak_goes_on_across_batches_and_fetchers(gateway: FakeGateway) -> None:
    """Batches of one album would otherwise never add up to a general fault."""
    ids = shelf(gateway, MAX_CONSECUTIVE_FAILURES)
    gateway.album_failure = CatalogUnavailableError("502")
    streak = FailureStreak()

    for value in ids[:-1]:
        batch = await AlbumFetcher(gateway, streak=streak).fetch([value])
        assert batch.counters == {"albums_failed": 1}
    with pytest.raises(CatalogUnavailableError):
        await AlbumFetcher(gateway, streak=streak).fetch([ids[-1]])


@pytest.mark.parametrize("error", [make_quota_error("/albums"), NotAuthorizedError("logged out")])
async def test_a_refusal_of_the_run_itself_is_not_retried_by_album(
    gateway: FakeGateway, error: ScraperError
) -> None:
    ids = shelf(gateway, 3)
    gateway.album_failure = error

    with pytest.raises(type(error)):
        await AlbumFetcher(gateway).fetch(ids)

    assert gateway.album_batches == [ids]
