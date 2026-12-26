const NAMES = { spotify: 'Spotify', discogs: 'Discogs', bandcamp: 'Bandcamp' } as const;

export type Source = keyof typeof NAMES;

/** The name of a source as it is written. */
export const sourceName = (source: Source): string => NAMES[source];
