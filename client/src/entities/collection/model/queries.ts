import { queryOptions } from '@tanstack/react-query';

import type { CollectionRepository } from './collection';

// Only a catalog build changes what these say, so the time of the last one is part of the key.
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
};
