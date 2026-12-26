"""The user's Spotify library. Spotify data only, so nothing here needs a fetch date."""

from datetime import datetime

from pydantic import Field

from uyemanager.api.v1.schemas.browse import (
    PageOut,
    Read,
)


class LibrarySummaryOut(Read):
    """The library as the latest scans saw it; `former_*` counts what was there earlier."""

    followed_artists: int
    followed_artists_walked: int = Field(description="Whose whole catalogue has been walked")
    saved_albums: int
    saved_albums_stored: int = Field(description="Stored in full")
    saved_tracks: int
    playlists: int
    playlists_current: int = Field(description="With the tracks of their newest version stored")
    former_followed_artists: int
    former_saved_albums: int
    former_saved_tracks: int
    former_playlists: int


class FollowedArtistOut(Read):
    spotify_id: str
    name: str
    url: str | None
    since: datetime = Field(description="When a scan first saw it followed")
    artist_id: int | None = Field(description="Null until a build has it")
    collected_at: datetime | None = Field(description="Its last full walk")
    releases_stored: int


class FollowedArtistPage(PageOut[FollowedArtistOut]):
    pass


class SavedAlbumOut(Read):
    spotify_id: str
    title: str
    artists: list[str]
    added_at: datetime
    group_id: int | None
    total_tracks: int
    tracks_stored: int
    cover_url: str | None
    url: str | None


class SavedAlbumPage(PageOut[SavedAlbumOut]):
    pass


class LibraryTrackOut(Read):
    spotify_id: str
    title: str
    artists: list[str]
    album: str
    duration_ms: int | None
    isrc: str | None
    url: str | None
    added_at: datetime | None
    track_id: int | None = Field(description="The recording of the catalog, once built")
    position: int | None = Field(description="In a playlist, from 0")


class LibraryTrackPage(PageOut[LibraryTrackOut]):
    pass


class PlaylistOut(Read):
    spotify_id: str
    name: str
    owner_name: str | None
    own: bool | None = Field(description="Null while no scan has said who the user is")
    total_tracks: int
    tracks_stored: int
    items_current: bool
    cover_url: str | None
    url: str | None


class PlaylistPage(PageOut[PlaylistOut]):
    pass
