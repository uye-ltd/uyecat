export const trackUri = (id: string): string => `spotify:track:${id}`;
export const albumContext = (id: string): string => `spotify:album:${id}`;
export const playlistContext = (id: string): string => `spotify:playlist:${id}`;
export const artistContext = (id: string): string => `spotify:artist:${id}`;

/** The id of a source key such as `spotify:4aaw`, or null when it is of another source. */
export function spotifyId(key: string): string | null {
  return key.startsWith('spotify:') ? key.slice('spotify:'.length) : null;
}
