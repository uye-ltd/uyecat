import type { LibraryTrack } from '@/entities/library';
import { playlistContext, trackUri } from '@/entities/playback';
import type { PlayRequest } from '@/entities/playback';

/** As many tracks as one request to Spotify takes. */
const MOST = 100;

/**
 * Plays from `track` on: the playlist itself, or the tracks listed from there, as the saved ones
 * have no list at Spotify to name.
 */
export function playFrom(
  track: LibraryTrack,
  tracks: readonly LibraryTrack[],
  playlist: string | undefined,
): PlayRequest {
  const pages = tracks.flatMap(({ spotify_id, track_id }) =>
    track_id === null ? [] : [[trackUri(spotify_id), `/tracks/${String(track_id)}`] as const],
  );
  const from = tracks.indexOf(track);
  return {
    ...(playlist === undefined
      ? {
          uris: tracks.slice(from, from + MOST).map(({ spotify_id }) => trackUri(spotify_id)),
          page: '/library?view=tracks',
        }
      : {
          context: playlistContext(playlist),
          page: `/library/playlists/${encodeURIComponent(playlist)}`,
        }),
    offset: trackUri(track.spotify_id),
    trackPages: Object.fromEntries(pages),
  };
}
