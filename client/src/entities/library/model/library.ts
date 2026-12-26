import type {
  FollowedArtistPage,
  LibrarySummaryOut,
  LibraryTrackPage,
  PlaylistOut,
  PlaylistPage,
  SavedAlbumPage,
} from '@/shared/api';

export type LibrarySummary = LibrarySummaryOut;
export type FollowedList = FollowedArtistPage;
export type FollowedArtist = FollowedArtistPage['items'][number];
export type SavedAlbumList = SavedAlbumPage;
export type SavedAlbum = SavedAlbumPage['items'][number];
export type LibraryTrackList = LibraryTrackPage;
export type LibraryTrack = LibraryTrackPage['items'][number];
export type PlaylistList = PlaylistPage;
export type Playlist = PlaylistOut;

/**
 * Port for the Spotify library as the scans have read it. `past` asks for what was there earlier
 * and is not now, instead.
 */
export interface LibraryRepository {
  summary(): Promise<LibrarySummary>;
  followed(past: boolean, cursor: string | null): Promise<FollowedList>;
  albums(past: boolean, cursor: string | null): Promise<SavedAlbumList>;
  tracks(past: boolean, cursor: string | null): Promise<LibraryTrackList>;
  playlists(past: boolean, cursor: string | null): Promise<PlaylistList>;
  playlist(id: string): Promise<Playlist>;
  playlistTracks(id: string, cursor: string | null): Promise<LibraryTrackList>;
}
