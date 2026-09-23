"""Small builders so database tests state only what they assert on."""

from datetime import UTC, date, datetime
from typing import Any
from uuid import uuid4

from spotify_scraper.domain.errors import QuotaExhaustedError
from spotify_scraper.domain.models import (
    Album,
    AlbumGroup,
    AlbumType,
    Artist,
    ArtistAlbumLink,
    ArtistCredit,
    Copyright,
    DataSource,
    EntityType,
    ExternalIds,
    Image,
    Playlist,
    PlaylistTrack,
    RawPayload,
    ReleaseDatePrecision,
    ScrapeTask,
    SourceId,
    TaskKind,
    TaskStatus,
    Track,
)

ARTIST_ID = "4Z8W4fKeB5YxbusRsdQVPb"
ALBUM_ID = "6dVIqQ8qmQ5GBnJ9shOYGE"
TRACK_ID = "0000000000000000000101"
GUEST_ID = "0000000000000000000003"


def sid(value: str, **overrides: Any) -> SourceId:  # noqa: ANN401
    """Build a Spotify SourceId with plausible provider links."""
    defaults: dict[str, Any] = {
        "source": DataSource.spotify,
        "uri": f"spotify:artist:{value}",
        "href": f"https://api.spotify.com/v1/artists/{value}",
        "external_url": f"https://open.spotify.com/artist/{value}",
    }
    return SourceId(value=value, **(defaults | overrides))


def make_artist(**overrides: Any) -> Artist:  # noqa: ANN401
    defaults: dict[str, Any] = {
        "source_id": sid(ARTIST_ID),
        "name": "Radiohead",
        "popularity": 79,
        "followers_total": 9123456,
        "genres": ("alternative rock", "art rock"),
        "images": (Image(url="https://i.scdn.co/image/large", width=640, height=640),),
    }
    return Artist(**(defaults | overrides))


def make_artist_credit(**overrides: Any) -> ArtistCredit:  # noqa: ANN401
    defaults: dict[str, Any] = {"source_id": sid(GUEST_ID), "name": "Guest Player"}
    return ArtistCredit(**(defaults | overrides))


def make_album(**overrides: Any) -> Album:  # noqa: ANN401
    defaults: dict[str, Any] = {
        "source_id": sid(ALBUM_ID),
        "name": "OK Computer",
        "album_type": AlbumType.album,
        "total_tracks": 12,
        "release_date_raw": "1997-05-28",
        "release_date": date(1997, 5, 28),
        "release_date_precision": ReleaseDatePrecision.day,
        "label": "XL Recordings",
        "popularity": 71,
        "external_ids": ExternalIds(upc="00602577246241"),
        "images": (Image(url="https://i.scdn.co/image/ok", width=640, height=640),),
        "artists": (ArtistCredit(source_id=sid(ARTIST_ID), name="Radiohead"),),
        "copyrights": (Copyright(text="1997 XL Recordings Ltd", type="C"),),
        "available_markets": ("US", "DE"),
    }
    return Album(**(defaults | overrides))


def make_track(**overrides: Any) -> Track:  # noqa: ANN401
    defaults: dict[str, Any] = {
        "source_id": sid(TRACK_ID),
        "album_source_id": sid(ALBUM_ID),
        "name": "Airbag",
        "track_number": 1,
        "duration_ms": 287373,
        "external_ids": ExternalIds(isrc="GBAYE9700001"),
        "artists": (ArtistCredit(source_id=sid(ARTIST_ID), name="Radiohead"),),
        "available_markets": ("US",),
    }
    return Track(**(defaults | overrides))


def make_link(**overrides: Any) -> ArtistAlbumLink:  # noqa: ANN401
    defaults: dict[str, Any] = {
        "artist_source_id": sid(ARTIST_ID),
        "album_source_id": sid(ALBUM_ID),
        "album_group": AlbumGroup.album,
    }
    return ArtistAlbumLink(**(defaults | overrides))


def make_raw_payload(**overrides: Any) -> RawPayload:  # noqa: ANN401
    defaults: dict[str, Any] = {
        "entity_type": EntityType.artist,
        "entity_source_id": sid(ARTIST_ID),
        "endpoint": f"/artists/{ARTIST_ID}",
        "payload": {"id": ARTIST_ID, "name": "Radiohead"},
        "fetched_at": datetime(2026, 1, 1, tzinfo=UTC),
    }
    return RawPayload(**(defaults | overrides))


def make_task(**overrides: Any) -> ScrapeTask:  # noqa: ANN401
    defaults: dict[str, Any] = {
        "id": uuid4(),
        "kind": TaskKind.artist_catalog,
        "status": TaskStatus.running,
        "started_at": datetime(2026, 1, 1, tzinfo=UTC),
        "target": ARTIST_ID,
        "params": {"market": "US", "include_groups": ["album", "single"]},
    }
    return ScrapeTask(**(defaults | overrides))


PLAYLIST_ID = "37i9dQZF1DXcBWIGoYBM5M"


def make_playlist(**overrides: Any) -> Playlist:  # noqa: ANN401
    defaults: dict[str, Any] = {
        "source_id": sid(PLAYLIST_ID),
        "name": "On Repeat",
        "owner_id": "igor",
        "snapshot_id": "snap-1",
        "total_tracks": 1,
    }
    return Playlist(**(defaults | overrides))


def make_playlist_track(track: Track | None = None, **overrides: Any) -> PlaylistTrack:  # noqa: ANN401
    entry = track or make_track()
    defaults: dict[str, Any] = {
        "track": entry,
        "position": 1,
        "raw": make_raw_payload(
            entity_type=EntityType.track,
            entity_source_id=entry.source_id,
            endpoint="/playlists/p/items",
        ),
    }
    return PlaylistTrack(**(defaults | overrides))


QUOTA_RESETS_AT = datetime(2026, 9, 21, 1, 40, tzinfo=UTC)


def make_quota_error(
    endpoint: str = "/me/playlists",
    resets_at: datetime = QUOTA_RESETS_AT,
) -> QuotaExhaustedError:
    return QuotaExhaustedError(f"rate limited until {resets_at:%H:%M UTC}", endpoint, resets_at)
