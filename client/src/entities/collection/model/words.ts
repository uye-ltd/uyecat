import { formatCount } from '@/shared/lib/time';

import type { LibraryRelation, ReleaseType } from './collection';

export const RELEASE_TYPES: Readonly<Record<ReleaseType, string>> = {
  album: 'Album',
  ep: 'EP',
  single: 'Single',
  compilation: 'Compilation',
  unknown: 'Release',
};

const tracks = (count: number) => `${formatCount(count)} saved ${count === 1 ? 'track' : 'tracks'}`;
const albums = (count: number) => `${formatCount(count)} saved ${count === 1 ? 'album' : 'albums'}`;

function parts(followed: boolean, savedAlbums: number, savedTracks: number): string[] {
  return [
    ...(followed ? ['followed'] : []),
    ...(savedAlbums > 0 ? [albums(savedAlbums)] : []),
    ...(savedTracks > 0 ? [tracks(savedTracks)] : []),
  ];
}

const capital = (words: string) => `${words.charAt(0).toUpperCase()}${words.slice(1)}`;

/** What the library has of an artist or label now: "Followed, 3 saved tracks". */
export function libraryWords({ followed, saved_albums, saved_tracks }: LibraryRelation): string {
  const found = parts(followed, saved_albums, saved_tracks);
  return found.length === 0 ? 'Not in library' : capital(found.join(', '));
}

/** What the library had and has no longer, or null. */
export function formerWords(relation: LibraryRelation): string | null {
  const found = parts(
    relation.followed_before,
    relation.saved_albums_before,
    relation.saved_tracks_before,
  );
  return found.length === 0 ? null : `Earlier: ${found.join(', ')}`;
}

const METHODS: Readonly<Record<string, string>> = {
  origin: 'The entry started from it',
  decision: 'Joined by your decision',
  barcode: 'Matched by barcode',
  shared_release: 'Matched by a shared release',
  shared_titles: 'Matched by shared titles',
  artist_title_year: 'Matched by artist, title and year',
  name: 'Matched by name',
  isrc: 'Matched by ISRC',
  artist_title_duration: 'Matched by artist, title and length',
};

/** How a source record came to be part of an entry. */
export const matchWords = (method: string): string =>
  METHODS[method] ?? `Matched by ${method.replaceAll('_', ' ')}`;
