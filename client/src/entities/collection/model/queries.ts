import { infiniteQueryOptions, queryOptions } from '@tanstack/react-query';

import type {
  CollectionRepository,
  EntryKind,
  EntryQuery,
  LookupKind,
  RecordKind,
  ReleaseQuery,
  TrackQuery,
} from './collection';

// Pages that were read stay for a while, so that going back finds the list as it was left.
const PAGES = { staleTime: 5 * 60_000, gcTime: 30 * 60_000 };

const nextPage = (page: { readonly next_cursor: string | null }) => page.next_cursor;

// Only a catalog build changes what these say, so the time of the last one is part of the key of
// the sizes and of what is new.
export const collectionQueries = {
  size: (repository: CollectionRepository, builtAt: string | null) =>
    queryOptions({
      queryKey: ['collection', 'size', builtAt],
      queryFn: () => repository.size(),
      staleTime: 60_000,
    }),
  recentReleases: (repository: CollectionRepository, builtAt: string | null, limit: number) =>
    queryOptions({
      queryKey: ['collection', 'recent', builtAt, limit],
      queryFn: () => repository.recentReleases(limit),
      staleTime: 60_000,
    }),
  entries: (repository: CollectionRepository, kind: EntryKind, query: EntryQuery) =>
    infiniteQueryOptions({
      queryKey: ['collection', 'entries', kind, query],
      queryFn: ({ pageParam }) => repository.entries(kind, query, pageParam),
      initialPageParam: null as string | null,
      getNextPageParam: nextPage,
      ...PAGES,
    }),
  entry: (repository: CollectionRepository, kind: EntryKind, id: number) =>
    queryOptions({
      queryKey: ['collection', 'entry', kind, id],
      queryFn: () => repository.entry(kind, id),
      ...PAGES,
      // A job may have changed what there is to load.
      staleTime: 30_000,
    }),
  releases: (repository: CollectionRepository, query: ReleaseQuery) =>
    infiniteQueryOptions({
      queryKey: ['collection', 'releases', query],
      queryFn: ({ pageParam }) => repository.releases(query, pageParam),
      initialPageParam: null as string | null,
      getNextPageParam: nextPage,
      ...PAGES,
    }),
  collaborators: (repository: CollectionRepository, artistId: number) =>
    infiniteQueryOptions({
      queryKey: ['collection', 'collaborators', artistId],
      queryFn: ({ pageParam }) => repository.collaborators(artistId, pageParam),
      initialPageParam: null as string | null,
      getNextPageParam: nextPage,
      ...PAGES,
    }),
  labelArtists: (repository: CollectionRepository, labelId: number) =>
    infiniteQueryOptions({
      queryKey: ['collection', 'label-artists', labelId],
      queryFn: ({ pageParam }) => repository.labelArtists(labelId, pageParam),
      initialPageParam: null as string | null,
      getNextPageParam: nextPage,
      ...PAGES,
    }),
  release: (repository: CollectionRepository, id: number) =>
    queryOptions({
      queryKey: ['collection', 'release', id],
      queryFn: () => repository.release(id),
      ...PAGES,
      staleTime: 30_000,
    }),
  tracks: (repository: CollectionRepository, query: TrackQuery) =>
    infiniteQueryOptions({
      queryKey: ['collection', 'tracks', query],
      queryFn: ({ pageParam }) => repository.tracks(query, pageParam),
      initialPageParam: null as string | null,
      getNextPageParam: nextPage,
      ...PAGES,
    }),
  track: (repository: CollectionRepository, id: number) =>
    queryOptions({
      queryKey: ['collection', 'track', id],
      queryFn: () => repository.track(id),
      ...PAGES,
      staleTime: 30_000,
    }),
  raw: (repository: CollectionRepository, kind: RecordKind, key: string) =>
    queryOptions({
      queryKey: ['collection', 'raw', kind, key],
      queryFn: () => repository.raw(kind, key),
      staleTime: 60_000,
    }),
  lookup: (repository: CollectionRepository, kind: LookupKind, key: string) =>
    queryOptions({
      queryKey: ['collection', 'lookup', kind, key],
      queryFn: () => repository.lookup(kind, key),
      retry: false,
    }),
  search: (repository: CollectionRepository, q: string, limit: number) =>
    queryOptions({
      queryKey: ['collection', 'search', q, limit],
      queryFn: () => repository.search(q, limit),
      staleTime: 60_000,
    }),
};
