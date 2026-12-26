import { infiniteQueryOptions, queryOptions } from '@tanstack/react-query';

import type { MatchKind, MatchRepository } from './match';

export const matchQueries = {
  latest: (repository: MatchRepository) =>
    queryOptions({
      queryKey: ['matches', 'latest'],
      queryFn: () => repository.latest(),
      staleTime: 30_000,
    }),
  /**
   * The queue of suggestions of one catalog build. It is kept still while it is being worked
   * through, so that the pair shown does not change under the keys.
   */
  review: (repository: MatchRepository, kind: MatchKind | undefined, builtAt: string | null) =>
    infiniteQueryOptions({
      queryKey: ['matches', 'review', kind ?? 'all', builtAt],
      queryFn: ({ pageParam }) => repository.suggestions(kind, pageParam),
      initialPageParam: null as string | null,
      getNextPageParam: (page) => page.next_cursor,
      staleTime: Infinity,
      gcTime: 0,
    }),
  // A build applies decisions, so the time of the last one is part of the key.
  decided: (repository: MatchRepository, kind: MatchKind | undefined, builtAt: string | null) =>
    infiniteQueryOptions({
      queryKey: ['matches', 'decided', kind ?? 'all', builtAt],
      queryFn: ({ pageParam }) => repository.decisions(kind, pageParam),
      initialPageParam: null as string | null,
      getNextPageParam: (page) => page.next_cursor,
      staleTime: 0,
    }),
  side: (repository: MatchRepository, kind: MatchKind, key: string) =>
    queryOptions({
      queryKey: ['matches', 'side', kind, key],
      queryFn: () => repository.side(kind, key),
      staleTime: 5 * 60_000,
    }),
};
