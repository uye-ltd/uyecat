import { queryOptions } from '@tanstack/react-query';

import type { MatchRepository } from './match';

export const matchQueries = {
  latest: (repository: MatchRepository) =>
    queryOptions({
      queryKey: ['matches', 'latest'],
      queryFn: () => repository.latest(),
      staleTime: 30_000,
    }),
};
