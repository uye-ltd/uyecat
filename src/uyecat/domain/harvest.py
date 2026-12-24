"""Entities derived from one input batch."""

from collections.abc import Iterable
from dataclasses import dataclass, field, fields, replace

from uyecat.domain.models import (
    Album,
    AlbumTrackLink,
    Artist,
    ArtistCredit,
    DataSource,
    ExternalIds,
    Playlist,
    Track,
)

_EXTERNAL_IDS = frozenset(item.name for item in fields(ExternalIds))
# What a payload may leave out of a track. The rest is identity, or always known.
_TRACK_FIELDS = frozenset(item.name for item in fields(Track)) - {
    "source_id",
    "album_source_id",
    "id",
    "album_id",
    "album",
    "present_fields",
    "external_ids",
    "fetched_at",
}


@dataclass(slots=True)
class Derived:
    """Entities recovered from one batch of payloads."""

    artists: list[Artist] = field(default_factory=list)
    albums: list[Album] = field(default_factory=list)
    album_stubs: list[Album] = field(default_factory=list)
    tracks: list[Track] = field(default_factory=list)
    playlists: list[Playlist] = field(default_factory=list)
    credits: list[ArtistCredit] = field(default_factory=list)
    # Filled by `merge` only: before it, every version of a track is there to say its own album.
    album_tracks: list[AlbumTrackLink] = field(default_factory=list)

    def add_track(self, track: Track | None) -> None:
        if track is None:
            return
        self.tracks.append(track)
        self.credits.extend(track.artists)
        if track.album is not None:
            self.album_stubs.append(track.album)
            self.credits.extend(track.album.artists)

    def add_album(self, album: Album | None) -> None:
        if album is None:
            return
        self.albums.append(album)
        self.credits.extend(album.artists)
        # A full album payload carried its first page of tracks; a mapper that once
        # dropped them can hand them back from here without touching the network.
        for track in album.tracks:
            self.add_track(track)


def merge(parts: Iterable[Derived]) -> Derived:
    """Everything in *parts*, oldest first, with each entity once.

    Stored in one go, the result leaves what storing the parts one after another would: the
    newest version of an entity wins, whole. Two kinds of partial version do not replace a
    fuller one. A simplified album newer than the full one is kept beside it, to be written
    over it, and a track keeps the fields that its newest version does not carry. The albums that
    the versions of a track were on are all kept, in ``album_tracks``.
    """
    type Key = tuple[DataSource, str]
    artists: dict[Key, Artist] = {}
    albums: dict[Key, Album] = {}
    stubs: dict[Key, Album] = {}
    tracks: dict[Key, Track] = {}
    playlists: dict[Key, Playlist] = {}
    credited: dict[Key, ArtistCredit] = {}
    album_tracks: list[AlbumTrackLink] = []
    for part in parts:
        credited.update((item.source_id.key, item) for item in part.credits)
        artists.update((item.source_id.key, item) for item in part.artists)
        playlists.update((item.source_id.key, item) for item in part.playlists)
        for album in part.albums:
            albums[album.source_id.key] = album
            stubs.pop(album.source_id.key, None)
        stubs.update((item.source_id.key, item) for item in part.album_stubs)
        for track in part.tracks:
            album_tracks.append(track.album_link)
            older = tracks.get(track.source_id.key)
            tracks[track.source_id.key] = track if older is None else _overlay(older, track)
    return Derived(
        artists=list(artists.values()),
        albums=list(albums.values()),
        album_stubs=list(stubs.values()),
        tracks=list(tracks.values()),
        playlists=list(playlists.values()),
        credits=list(credited.values()),
        album_tracks=album_tracks,
    )


def _overlay(older: Track, newer: Track) -> Track:
    """*newer*, with the fields that only *older* carries."""
    if newer.present_fields is None:
        return newer
    known = _TRACK_FIELDS | _EXTERNAL_IDS
    kept = known & (known if older.present_fields is None else older.present_fields)
    kept -= newer.present_fields
    return replace(
        newer,
        present_fields=newer.present_fields | kept,
        external_ids=replace(
            newer.external_ids,
            **{name: getattr(older.external_ids, name) for name in kept & _EXTERNAL_IDS},
        ),
        **{name: getattr(older, name) for name in kept & _TRACK_FIELDS},
    )
