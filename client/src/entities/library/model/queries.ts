import { infiniteQueryOptions, queryOptions } from '@tanstack/react-query';

import type { LibraryRepository } from './library';

// Pages that were read stay for a while, so that going back finds the list as it was left.
const PAGES = { staleTime: 60_000, gcTime: 30 * 60_000 };

const paged = <Page extends { readonly next_cursor: string | null }>(
  key: readonly unknown[],
  read: (cursor: string | null) => Promise<Page>,
) =>
  infiniteQueryOptions({
    queryKey: ['library', ...key],
    queryFn: ({ pageParam }) => read(pageParam),
    initialPageParam: null as string | null,
    getNextPageParam: (page: Page) => page.next_cursor,
    ...PAGES,
  });

export const libraryQueries = {
  summary: (repository: LibraryRepository) =>
    queryOptions({
      queryKey: ['library', 'summary'],
      queryFn: () => repository.summary(),
      ...PAGES,
    }),
  followed: (repository: LibraryRepository, past: boolean) =>
    paged(['followed', past], (cursor) => repository.followed(past, cursor)),
  albums: (repository: LibraryRepository, past: boolean) =>
    paged(['albums', past], (cursor) => repository.albums(past, cursor)),
  tracks: (repository: LibraryRepository, past: boolean) =>
    paged(['tracks', past], (cursor) => repository.tracks(past, cursor)),
  playlists: (repository: LibraryRepository, past: boolean) =>
    paged(['playlists', past], (cursor) => repository.playlists(past, cursor)),
  playlist: (repository: LibraryRepository, id: string) =>
    queryOptions({
      queryKey: ['library', 'playlist', id],
      queryFn: () => repository.playlist(id),
      ...PAGES,
    }),
  playlistTracks: (repository: LibraryRepository, id: string) =>
    paged(['playlist-tracks', id], (cursor) => repository.playlistTracks(id, cursor)),
};
