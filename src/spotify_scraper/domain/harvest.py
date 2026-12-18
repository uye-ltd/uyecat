"""Entities derived from one input batch."""

from dataclasses import dataclass, field

from spotify_scraper.domain.models import Album, Artist, ArtistCredit, Playlist, Track


@dataclass(slots=True)
class Derived:
    """Entities recovered from one batch of payloads."""

    artists: list[Artist] = field(default_factory=list)
    albums: list[Album] = field(default_factory=list)
    album_stubs: list[Album] = field(default_factory=list)
    tracks: list[Track] = field(default_factory=list)
    playlists: list[Playlist] = field(default_factory=list)
    credits: list[ArtistCredit] = field(default_factory=list)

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

    def extend(self, other: "Derived") -> None:
        self.artists.extend(other.artists)
        self.albums.extend(other.albums)
        self.album_stubs.extend(other.album_stubs)
        self.tracks.extend(other.tracks)
        self.playlists.extend(other.playlists)
        self.credits.extend(other.credits)
