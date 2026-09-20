from collections.abc import Callable
from datetime import date
from typing import Any

import pytest

from spotify_scraper.domain.models import (
    Album,
    AlbumGroup,
    AlbumType,
    Artist,
    ReleaseDatePrecision,
    SourceId,
)
from spotify_scraper.infrastructure.spotify import mappers
from spotify_scraper.infrastructure.spotify.schemas import (
    AlbumBaseSchema,
    AlbumSchema,
    ArtistSchema,
    PlaylistSchema,
    SimplifiedAlbumSchema,
    SimplifiedArtistSchema,
    SimplifiedTrackSchema,
    SpotifySchema,
    TrackSchema,
)

Fixture = Callable[[str], dict[str, Any]]


def artist_of(payload: dict[str, Any]) -> Artist:
    """Map an artist payload that is expected to be identifiable."""
    artist = mappers.to_artist(ArtistSchema.model_validate(payload))
    assert artist is not None
    return artist


def album_of(schema: AlbumBaseSchema) -> Album:
    album = mappers.to_album(schema)
    assert album is not None
    return album


@pytest.mark.parametrize(
    ("raw", "precision", "expected"),
    [
        ("1997-05-28", "day", date(1997, 5, 28)),
        ("1981-12", "month", date(1981, 12, 1)),
        ("2001", "year", date(2001, 1, 1)),
        ("2001-07-04", "year", date(2001, 1, 1)),
        ("2001-07-04", "month", date(2001, 7, 1)),
        (None, "day", None),
        ("", "day", None),
        ("not-a-date", "day", None),
        ("0000", "year", None),
    ],
)
def test_release_date_is_normalised_to_the_start_of_its_period(
    raw: str | None, precision: str, expected: date | None
) -> None:
    assert mappers.parse_release_date(raw, precision) == expected


@pytest.mark.parametrize(
    ("raw", "declared", "expected"),
    [
        ("1997-05-28", "day", ReleaseDatePrecision.day),
        ("1997-05", None, ReleaseDatePrecision.month),
        ("1997", None, ReleaseDatePrecision.year),
        ("1997-05-28", None, ReleaseDatePrecision.day),
        (None, None, None),
        ("1997", "decade", ReleaseDatePrecision.day),
    ],
)
def test_precision_falls_back_to_the_shape_of_the_raw_date(
    raw: str | None, declared: str | None, expected: ReleaseDatePrecision | None
) -> None:
    assert mappers.infer_precision(raw, declared) == expected


def test_artist_carries_the_deprecated_metrics_when_present(spotify_fixture: Fixture) -> None:
    artist = artist_of(spotify_fixture("artist"))

    assert artist.source_id.value == "4Z8W4fKeB5YxbusRsdQVPb"
    assert artist.name == "Radiohead"
    assert artist.popularity == 79
    assert artist.followers_total == 9123456
    assert artist.genres == ("alternative rock", "art rock")
    assert [image.width for image in artist.images] == [640, 160]
    assert artist.source_id.external_url == (
        "https://open.spotify.com/artist/4Z8W4fKeB5YxbusRsdQVPb"
    )


def test_artist_tolerates_omitted_deprecated_fields() -> None:
    artist = artist_of({"id": "x", "name": "Nameless"})

    assert artist.popularity is None
    assert artist.followers_total is None
    assert artist.genres == ()
    assert artist.images == ()


def test_full_album_maps_label_copyrights_and_external_ids(spotify_fixture: Fixture) -> None:
    album = album_of(AlbumSchema.model_validate(spotify_fixture("album")))

    assert album.album_type is AlbumType.album
    assert album.label == "XL Recordings"
    assert album.popularity == 71
    assert album.external_ids.upc == "00602577246241"
    assert {c.type for c in album.copyrights} == {"C", "P"}
    assert album.release_date == date(1997, 5, 28)
    assert album.restriction_reason is not None
    assert album.artists[0].name == "Radiohead"


def test_simplified_album_leaves_full_only_fields_empty(spotify_fixture: Fixture) -> None:
    page = spotify_fixture("artist_albums_page")
    album = album_of(SimplifiedAlbumSchema.model_validate(page["items"][0]))

    assert album.label is None
    assert album.popularity is None
    assert album.copyrights == ()
    assert album.external_ids.upc is None


def test_album_group_prefers_the_explicit_value(spotify_fixture: Fixture) -> None:
    page = spotify_fixture("artist_albums_page")
    schema = SimplifiedAlbumSchema.model_validate(page["items"][1])
    album = album_of(schema)

    assert mappers.to_album_group(schema, album) is AlbumGroup.appears_on


def test_album_group_falls_back_to_the_album_type(spotify_fixture: Fixture) -> None:
    page = spotify_fixture("artist_albums_page")
    payload = dict(page["items"][1])
    del payload["album_group"]
    schema = SimplifiedAlbumSchema.model_validate(payload)

    assert mappers.to_album_group(schema, album_of(schema)) is AlbumGroup.compilation


def test_full_track_maps_isrc_and_popularity(spotify_fixture: Fixture) -> None:
    payload = spotify_fixture("track_0000000000000000000102")
    track = mappers.to_track(
        TrackSchema.model_validate(payload), SourceId(value="6dVIqQ8qmQ5GBnJ9shOYGE")
    )

    assert track is not None
    assert track.external_ids.isrc == "GBAYE9700002"
    assert track.popularity == 72
    assert track.track_number == 2
    assert [ref.name for ref in track.artists] == ["Radiohead", "Guest Player"]


def test_simplified_track_has_no_isrc(spotify_fixture: Fixture) -> None:
    payload = spotify_fixture("album_tracks_page")["items"][0]
    track = mappers.to_track(
        SimplifiedTrackSchema.model_validate(payload), SourceId(value="album-1")
    )

    assert track is not None
    assert track.album_source_id.value == "album-1"
    assert track.external_ids.isrc is None
    assert track.popularity is None


def test_local_track_without_an_id_is_dropped() -> None:
    schema = SimplifiedTrackSchema.model_validate({"name": "Local file", "is_local": True})

    assert mappers.to_track(schema, SourceId(value="album-1")) is None


def test_unknown_enum_values_fall_back_instead_of_raising() -> None:
    schema = AlbumSchema.model_validate(
        {"id": "a", "album_type": "ep", "restrictions": {"reason": "licensing"}}
    )
    album = album_of(schema)

    assert album.album_type is AlbumType.album
    assert album.restriction_reason is not None
    assert album.restriction_reason.value == "unknown"


@pytest.mark.parametrize(
    ("schema", "payload", "field"),
    [
        (PlaylistSchema, {"id": "p", "images": None}, "images"),
        (ArtistSchema, {"id": "a", "genres": None}, "genres"),
        (ArtistSchema, {"id": "a", "images": None}, "images"),
        (AlbumSchema, {"id": "b", "available_markets": None}, "available_markets"),
        (AlbumSchema, {"id": "b", "copyrights": None}, "copyrights"),
    ],
)
def test_a_null_collection_reads_as_empty(
    schema: type[SpotifySchema], payload: dict[str, Any], field: str
) -> None:
    """Spotify sends `null` for empty collections — seen on playlists with no cover."""
    assert getattr(schema.model_validate(payload), field) == ()


def test_a_null_name_reads_as_empty() -> None:
    """Taken-down tracks and their albums come back with a null name."""
    assert SimplifiedArtistSchema.model_validate({"id": "a", "name": None}).name == ""


def test_a_declared_optional_keeps_its_none() -> None:
    parsed = SimplifiedArtistSchema.model_validate({"id": "a", "href": None})

    assert parsed.href is None


def test_a_supplied_value_wins_over_the_default() -> None:
    assert SimplifiedArtistSchema.model_validate({"id": "a", "name": "Real"}).name == "Real"


def test_a_real_collection_is_untouched() -> None:
    parsed = PlaylistSchema.model_validate({"id": "p", "images": [{"url": "u"}]})

    assert [image.url for image in parsed.images] == ["u"]


def test_playlists_map_their_owner_and_snapshot(spotify_fixture: Fixture) -> None:
    playlist = mappers.to_playlist(PlaylistSchema.model_validate(spotify_fixture("playlist")))
    assert playlist is not None

    assert playlist.source_id.value == "37i9dQZF1DXcBWIGoYBM5M"
    assert playlist.name == "On Repeat"
    assert playlist.owner_id == "igor"
    assert playlist.owner_name == "Igor"
    assert playlist.snapshot_id == "abc123snapshot"
    assert playlist.total_tracks == 2
    assert playlist.public is False


def test_a_playlist_without_an_owner_is_fine() -> None:
    playlist = mappers.to_playlist(PlaylistSchema.model_validate({"id": "p", "name": "n"}))
    assert playlist is not None

    assert playlist.owner_id is None
    assert playlist.total_tracks == 0


def test_an_artist_without_an_id_is_dropped() -> None:
    """Credits and nested objects lose their id once the entity leaves the catalog."""
    assert mappers.to_artist(ArtistSchema.model_validate({"name": "Gone"})) is None


def test_an_album_without_an_id_is_dropped() -> None:
    assert mappers.to_album(AlbumSchema.model_validate({"name": "Gone"})) is None


def test_a_playlist_without_an_id_is_dropped() -> None:
    assert mappers.to_playlist(PlaylistSchema.model_validate({"name": "Gone"})) is None


def test_unidentifiable_credits_are_filtered_out() -> None:
    schemas = [
        SimplifiedArtistSchema.model_validate({"id": "a1", "name": "Kept"}),
        SimplifiedArtistSchema.model_validate({"name": "Dropped"}),
    ]

    mapped = mappers.to_artist_credits(schemas)

    assert [credit.name for credit in mapped] == ["Kept"]


def test_an_album_keeps_only_identifiable_credits() -> None:
    album = album_of(
        AlbumSchema.model_validate(
            {"id": "a", "artists": [{"id": "x", "name": "Kept"}, {"name": "Dropped"}]}
        )
    )

    assert [credit.name for credit in album.artists] == ["Kept"]


def test_a_full_album_keeps_the_tracks_it_arrived_with(spotify_fixture: Fixture) -> None:
    """They come inside the payload, so re-reading them from /albums/{id}/tracks is waste."""
    album = album_of(AlbumSchema.model_validate(spotify_fixture("album")))

    assert [track.name for track in album.tracks] == ["Airbag", "Paranoid Android"]
    assert album.tracks[0].album_source_id == album.source_id
    assert album.tracks_total == 2


def test_a_simplified_album_lists_no_tracks(spotify_fixture: Fixture) -> None:
    page = spotify_fixture("artist_albums_page")

    album = album_of(SimplifiedAlbumSchema.model_validate(page["items"][0]))

    assert album.tracks == ()
    assert album.tracks_total is None


def test_a_short_page_says_how_many_are_missing(spotify_fixture: Fixture) -> None:
    payload = spotify_fixture("me_albums")["items"][0]["album"]

    album = album_of(AlbumSchema.model_validate(payload))

    assert len(album.tracks) == 2
    assert album.tracks_total == 3


def test_a_track_without_an_id_is_dropped_from_the_album() -> None:
    schema = AlbumSchema.model_validate(
        {"id": "b", "tracks": {"total": 1, "items": [{"name": "Withdrawn"}]}}
    )

    album = album_of(schema)

    assert album.tracks == ()
    assert album.tracks_total == 1
