"""The /me/* reads, against recorded payloads shaped by the OpenAPI schema."""

from collections.abc import Callable
from typing import Any

import httpx
import pytest
import respx

from uyecat.domain.errors import (
    PlaylistUnavailableError,
)
from uyecat.infra.spotify.client import (
    SpotifyHttpClient,
)
from uyecat.infra.spotify.errors import (
    SpotifyApiError,
)
from uyecat.infra.spotify.library_gateway import (
    SpotifyLibraryGateway,
)
from uyecat_tests.spotify.conftest import (
    BASE_URL,
)

Fixture = Callable[[str], dict[str, Any]]

ARTIST_ID = "4Z8W4fKeB5YxbusRsdQVPb"
ALBUM_ID = "6dVIqQ8qmQ5GBnJ9shOYGE"
PLAYLIST_ID = "37i9dQZF1DXcBWIGoYBM5M"
TRACK_IDS = ("0000000000000000000101", "0000000000000000000102")


@pytest.fixture
def library(client: SpotifyHttpClient) -> SpotifyLibraryGateway:
    return SpotifyLibraryGateway(client, market="US")


# --- followed artists ------------------------------------------------------


@respx.mock
async def test_followed_artists_come_back_whole(
    library: SpotifyLibraryGateway, spotify_fixture: Fixture
) -> None:
    respx.get(f"{BASE_URL}/me/following").mock(
        return_value=httpx.Response(200, json=spotify_fixture("me_following"))
    )

    found = [item async for item in library.iter_followed_artists()]

    assert [item.value.source_id.value for item in found] == [ARTIST_ID]
    assert found[0].value.genres == ("alternative rock", "art rock")
    assert found[0].value.followers_total == 9123456


@respx.mock
async def test_following_asks_for_artists_by_cursor(
    library: SpotifyLibraryGateway, spotify_fixture: Fixture
) -> None:
    route = respx.get(f"{BASE_URL}/me/following").mock(
        return_value=httpx.Response(200, json=spotify_fixture("me_following"))
    )

    _ = [item async for item in library.iter_followed_artists()]

    params = route.calls.last.request.url.params
    assert params["type"] == "artist"
    assert "offset" not in params


@respx.mock
async def test_following_walks_the_cursor(
    library: SpotifyLibraryGateway, spotify_fixture: Fixture
) -> None:
    first = spotify_fixture("me_following")
    first["artists"]["next"] = "https://api.spotify.com/v1/me/following?after=x"
    first["artists"]["cursors"] = {"after": "cursor-1"}
    second = spotify_fixture("me_following")
    route = respx.get(f"{BASE_URL}/me/following").mock(
        side_effect=[httpx.Response(200, json=first), httpx.Response(200, json=second)]
    )

    found = [item async for item in library.iter_followed_artists()]

    assert len(found) == 2
    assert route.calls[1].request.url.params["after"] == "cursor-1"


# --- saved tracks and albums ----------------------------------------------


@respx.mock
async def test_saved_tracks_carry_added_at(
    library: SpotifyLibraryGateway, spotify_fixture: Fixture
) -> None:
    respx.get(f"{BASE_URL}/me/tracks").mock(
        return_value=httpx.Response(200, json=spotify_fixture("me_tracks"))
    )

    found = [item async for item in library.iter_saved_tracks()]

    assert [item.value.source_id.value for item in found] == list(TRACK_IDS)
    assert found[0].added_at is not None
    assert found[0].added_at.year == 2026
    assert found[0].value.external_ids.isrc == "GBAYE9700001"


@respx.mock
async def test_saved_tracks_are_bound_to_their_album(
    library: SpotifyLibraryGateway, spotify_fixture: Fixture
) -> None:
    respx.get(f"{BASE_URL}/me/tracks").mock(
        return_value=httpx.Response(200, json=spotify_fixture("me_tracks"))
    )

    found = [item async for item in library.iter_saved_tracks()]

    assert {item.value.album_source_id.value for item in found} == {ALBUM_ID}


@respx.mock
async def test_a_saved_entry_without_a_track_is_skipped(
    library: SpotifyLibraryGateway,
) -> None:
    respx.get(f"{BASE_URL}/me/tracks").mock(
        return_value=httpx.Response(
            200, json={"items": [{"added_at": "2026-01-01T00:00:00Z"}], "next": None}
        )
    )

    assert [item async for item in library.iter_saved_tracks()] == []


@respx.mock
async def test_saved_albums_come_back_whole(
    library: SpotifyLibraryGateway, spotify_fixture: Fixture
) -> None:
    respx.get(f"{BASE_URL}/me/albums").mock(
        return_value=httpx.Response(200, json=spotify_fixture("me_albums"))
    )

    found = [item async for item in library.iter_saved_albums()]

    assert [item.value.source_id.value for item in found] == [ALBUM_ID]
    assert found[0].value.label == "XL Recordings"
    assert found[0].added_at is not None


# --- playlists -------------------------------------------------------------


@respx.mock
async def test_my_playlists_are_mapped(
    library: SpotifyLibraryGateway, spotify_fixture: Fixture
) -> None:
    respx.get(f"{BASE_URL}/me/playlists").mock(
        return_value=httpx.Response(200, json=spotify_fixture("me_playlists"))
    )

    found = [item async for item in library.iter_my_playlists()]

    assert found[0].value.source_id.value == PLAYLIST_ID
    assert found[0].value.name == "On Repeat"
    assert found[0].value.owner_id == "igor"
    assert found[0].value.snapshot_id == "abc123snapshot"
    assert found[0].value.total_tracks == 2
    assert found[0].value.public is False


@respx.mock
async def test_one_playlist_is_fetched_directly(
    library: SpotifyLibraryGateway, spotify_fixture: Fixture
) -> None:
    respx.get(f"{BASE_URL}/playlists/{PLAYLIST_ID}").mock(
        return_value=httpx.Response(200, json=spotify_fixture("playlist"))
    )

    fetched = await library.get_playlist(PLAYLIST_ID)

    assert fetched.value.source_id.value == PLAYLIST_ID
    assert fetched.raw.endpoint == f"/playlists/{PLAYLIST_ID}"


@respx.mock
@pytest.mark.parametrize("status", [403, 404])
async def test_a_refused_playlist_is_told_apart_from_other_failures(
    library: SpotifyLibraryGateway, status: int
) -> None:
    respx.get(f"{BASE_URL}/playlists/{PLAYLIST_ID}/items").mock(
        return_value=httpx.Response(status, json={"error": {"message": "no"}})
    )

    with pytest.raises(PlaylistUnavailableError, match=str(status)):
        _ = [entry async for entry in library.iter_playlist_items(PLAYLIST_ID)]


@respx.mock
async def test_playlist_items_keep_their_order_and_credits(
    library: SpotifyLibraryGateway, spotify_fixture: Fixture
) -> None:
    respx.get(f"{BASE_URL}/playlists/{PLAYLIST_ID}/items").mock(
        return_value=httpx.Response(200, json=spotify_fixture("playlist_items"))
    )

    entries = [entry async for entry in library.iter_playlist_items(PLAYLIST_ID)]

    assert [entry.track.source_id.value for entry in entries] == list(TRACK_IDS)
    assert entries[0].added_by_id == "igor"
    assert entries[0].added_at is not None
    # The episode sits between them, so positions reflect the real listing.
    assert [entry.position for entry in entries] == [1, 3]


@respx.mock
async def test_episodes_are_dropped_from_playlist_items(
    library: SpotifyLibraryGateway, spotify_fixture: Fixture
) -> None:
    respx.get(f"{BASE_URL}/playlists/{PLAYLIST_ID}/items").mock(
        return_value=httpx.Response(200, json=spotify_fixture("playlist_items"))
    )

    entries = [entry async for entry in library.iter_playlist_items(PLAYLIST_ID)]

    assert all(entry.track.name != "A podcast" for entry in entries)


@respx.mock
async def test_the_playlist_endpoint_is_the_non_deprecated_one(
    library: SpotifyLibraryGateway, spotify_fixture: Fixture
) -> None:
    route = respx.get(f"{BASE_URL}/playlists/{PLAYLIST_ID}/items").mock(
        return_value=httpx.Response(200, json=spotify_fixture("playlist_items"))
    )

    _ = [entry async for entry in library.iter_playlist_items(PLAYLIST_ID)]

    assert route.calls.last.request.url.path.endswith("/items")


# --- current user ----------------------------------------------------------


@respx.mock
async def test_the_current_user_is_read_from_me(
    library: SpotifyLibraryGateway, spotify_fixture: Fixture
) -> None:
    respx.get(f"{BASE_URL}/me").mock(return_value=httpx.Response(200, json=spotify_fixture("me")))

    assert await library.current_user_id() == "igor"


@respx.mock
async def test_a_removed_track_is_skipped(library: SpotifyLibraryGateway) -> None:
    """Spotify keeps the slot but nulls the album id when a track leaves the catalog."""
    respx.get(f"{BASE_URL}/playlists/{PLAYLIST_ID}/items").mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {"added_at": None, "track": {"id": None, "name": None, "album": None}},
                    {
                        "added_at": None,
                        "track": {"id": "t", "name": None, "album": {"id": None}},
                    },
                ],
                "next": None,
            },
        )
    )

    assert [entry async for entry in library.iter_playlist_items(PLAYLIST_ID)] == []


@respx.mock
async def test_a_saved_track_without_an_album_id_is_skipped(
    library: SpotifyLibraryGateway,
) -> None:
    respx.get(f"{BASE_URL}/me/tracks").mock(
        return_value=httpx.Response(
            200,
            json={"items": [{"track": {"id": "t", "album": {"id": None}}}], "next": None},
        )
    )

    assert [item async for item in library.iter_saved_tracks()] == []


@respx.mock
async def test_a_saved_album_without_an_id_is_skipped(
    library: SpotifyLibraryGateway,
) -> None:
    respx.get(f"{BASE_URL}/me/albums").mock(
        return_value=httpx.Response(
            200, json={"items": [{"album": {"id": None, "name": "gone"}}], "next": None}
        )
    )

    assert [item async for item in library.iter_saved_albums()] == []


@respx.mock
async def test_a_playlist_with_no_cover_is_fine(library: SpotifyLibraryGateway) -> None:
    respx.get(f"{BASE_URL}/me/playlists").mock(
        return_value=httpx.Response(
            200, json={"items": [{"id": PLAYLIST_ID, "name": "Bare", "images": None}], "next": None}
        )
    )

    found = [item async for item in library.iter_my_playlists()]

    assert found[0].value.images == ()


@respx.mock
async def test_an_unexpected_library_item_is_an_api_error(library: SpotifyLibraryGateway) -> None:
    respx.get(f"{BASE_URL}/me/tracks").mock(
        return_value=httpx.Response(200, json={"items": [{"track": "text"}], "next": None})
    )

    with pytest.raises(SpotifyApiError, match="unexpected response shape"):
        [item async for item in library.iter_saved_tracks()]


# --- the February 2026 renames: tracks -> items, track -> item -------------


def renamed_items(fixture: dict[str, Any], *, keep_old: bool = False) -> dict[str, Any]:
    entries = [{**entry, "item": entry["track"]} for entry in fixture["items"]]
    if not keep_old:
        entries = [{k: v for k, v in e.items() if k != "track"} for e in entries]
    return {**fixture, "items": entries}


@pytest.mark.parametrize("keep_old", [False, True])
@respx.mock
async def test_playlist_items_are_read_under_the_new_key(
    library: SpotifyLibraryGateway, spotify_fixture: Fixture, keep_old: bool
) -> None:
    respx.get(f"{BASE_URL}/playlists/{PLAYLIST_ID}/items").mock(
        return_value=httpx.Response(
            200, json=renamed_items(spotify_fixture("playlist_items"), keep_old=keep_old)
        )
    )

    entries = [entry async for entry in library.iter_playlist_items(PLAYLIST_ID)]

    assert [entry.track.source_id.value for entry in entries] == list(TRACK_IDS)
    assert [entry.position for entry in entries] == [1, 3]


@respx.mock
async def test_a_removed_track_under_the_new_key_is_skipped(
    library: SpotifyLibraryGateway,
) -> None:
    respx.get(f"{BASE_URL}/playlists/{PLAYLIST_ID}/items").mock(
        return_value=httpx.Response(200, json={"items": [{"item": None}], "next": None})
    )

    assert [entry async for entry in library.iter_playlist_items(PLAYLIST_ID)] == []


@respx.mock
async def test_an_entry_with_neither_key_is_a_format_error(
    library: SpotifyLibraryGateway,
) -> None:
    """Skipping it would let an empty listing erase the stored playlist."""
    respx.get(f"{BASE_URL}/playlists/{PLAYLIST_ID}/items").mock(
        return_value=httpx.Response(200, json={"items": [{"added_at": None}], "next": None})
    )

    with pytest.raises(SpotifyApiError, match="neither"):
        _ = [entry async for entry in library.iter_playlist_items(PLAYLIST_ID)]


@pytest.mark.parametrize("keep_old", [False, True])
@respx.mock
async def test_the_track_count_is_read_under_the_new_key(
    library: SpotifyLibraryGateway, spotify_fixture: Fixture, keep_old: bool
) -> None:
    payload = spotify_fixture("playlist")
    payload["items"] = {**payload["tracks"], "total": 7}
    if not keep_old:
        del payload["tracks"]
    respx.get(f"{BASE_URL}/playlists/{PLAYLIST_ID}").mock(
        return_value=httpx.Response(200, json=payload)
    )

    assert (await library.get_playlist(PLAYLIST_ID)).value.total_tracks == 7


@respx.mock
async def test_a_null_new_key_falls_back_to_the_old_one(
    library: SpotifyLibraryGateway, spotify_fixture: Fixture
) -> None:
    payload = {**spotify_fixture("playlist"), "items": None}
    respx.get(f"{BASE_URL}/playlists/{PLAYLIST_ID}").mock(
        return_value=httpx.Response(200, json=payload)
    )

    assert (await library.get_playlist(PLAYLIST_ID)).value.total_tracks == 2


@respx.mock
async def test_a_null_entry_keeps_its_position(
    library: SpotifyLibraryGateway, spotify_fixture: Fixture
) -> None:
    listing = spotify_fixture("playlist_items")
    listing["items"] = [None, listing["items"][0]]
    respx.get(f"{BASE_URL}/playlists/{PLAYLIST_ID}/items").mock(
        return_value=httpx.Response(200, json=listing)
    )

    entries = [entry async for entry in library.iter_playlist_items(PLAYLIST_ID)]

    assert [entry.position for entry in entries] == [2]
