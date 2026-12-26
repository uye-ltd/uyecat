import type {
  FollowedArtistOut,
  LibrarySummaryOut,
  LibraryTrackOut,
  PlaylistOut,
  SavedAlbumOut,
} from '@/shared/api';

import { COVER } from './records-data';

// An invented Spotify library: a little of each kind, with one artist no longer followed.

const DAY = 86_400_000;
const at = (now: Date, days: number) => new Date(now.getTime() - days * DAY).toISOString();

export function createLibrarySummary(): LibrarySummaryOut {
  return {
    followed_artists: 2,
    followed_artists_walked: 1,
    saved_albums: 1,
    saved_albums_stored: 1,
    saved_tracks: 2,
    playlists: 2,
    playlists_current: 1,
    former_followed_artists: 1,
    former_saved_albums: 0,
    former_saved_tracks: 0,
    former_playlists: 0,
  };
}

export function createFollowed(past: boolean, now: Date = new Date()): FollowedArtistOut[] {
  const artist = (
    id: number | null,
    name: string,
    collected: boolean,
    stored: number,
  ): FollowedArtistOut => ({
    spotify_id: name.toLowerCase().replaceAll(' ', ''),
    name,
    url: 'https://example.com/spotify/artist',
    since: at(now, 40),
    artist_id: id,
    collected_at: collected ? at(now, 3) : null,
    releases_stored: stored,
  });
  return past
    ? [artist(3, 'Paper Lanterns', true, 4)]
    : [artist(1, 'Glass Orchard', true, 12), artist(null, 'Harbour Lights', false, 0)];
}

export function createSavedAlbums(now: Date = new Date()): SavedAlbumOut[] {
  return [
    {
      spotify_id: 'lowtide',
      title: 'Low Tide',
      artists: ['Glass Orchard'],
      added_at: at(now, 5),
      group_id: 101,
      total_tracks: 2,
      tracks_stored: 2,
      cover_url: COVER,
      url: 'https://example.com/spotify/lowtide',
    },
  ];
}

export function createLibraryTracks(ordered: boolean, now: Date = new Date()): LibraryTrackOut[] {
  return ['Tidewater', 'Salt Marsh'].map((title, place) => ({
    spotify_id: title.toLowerCase().replaceAll(' ', ''),
    title,
    artists: ['Glass Orchard'],
    album: 'Low Tide',
    duration_ms: 185_000,
    isrc: `ZZAAA260000${String(place + 1)}`,
    url: 'https://example.com/spotify/track',
    added_at: at(now, place + 1),
    track_id: place === 0 ? 1 : null,
    position: ordered ? place : null,
  }));
}

export function createPlaylists(): PlaylistOut[] {
  const playlist = (id: string, name: string, own: boolean, current: boolean): PlaylistOut => ({
    spotify_id: id,
    name,
    owner_name: own ? 'demo' : 'Another Listener',
    own,
    total_tracks: 2,
    tracks_stored: current ? 2 : 0,
    items_current: current,
    cover_url: null,
    url: `https://open.spotify.com/playlist/${id}`,
  });
  return [
    playlist('morning', 'Morning Walk', true, true),
    playlist('quiet', 'Quiet Hours', false, false),
  ];
}
