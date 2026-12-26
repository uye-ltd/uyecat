/** The lists of the library; the address says which one is shown. */
export const LIBRARY_VIEWS = ['artists', 'albums', 'tracks', 'playlists'] as const;

export type LibraryView = (typeof LIBRARY_VIEWS)[number];
