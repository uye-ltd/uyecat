import { queryOptions } from '@tanstack/react-query';

import { pollAfter } from '@/shared/api';

import type { Overview } from './overview';
import type { OverviewRepository } from './repository';

/** Query keys of the overview. */
const overviewKeys = { all: ['overview'] as const };

/** The overview, read again as often as its last answer asks. */
export const overviewQueries = {
  current: (repository: OverviewRepository) =>
    queryOptions({
      queryKey: overviewKeys.all,
      queryFn: () => repository.read(),
      refetchInterval: pollAfter((overview: Overview) => overview.poll_after_seconds),
      // Older than one poll: a screen that opens reads it again.
      staleTime: 2000,
    }),
};
