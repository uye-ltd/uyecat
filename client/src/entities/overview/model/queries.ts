import { queryOptions } from '@tanstack/react-query';

import { pollAfter } from '@/shared/api';

import type { Overview, Reparse } from './overview';
import type { OverviewRepository } from './repository';

/** Query keys of the overview. */
const overviewKeys = { all: ['overview'] as const, reparse: ['reparse'] as const };

const isUnderWay = (run: Reparse | undefined): boolean =>
  run !== undefined && (run.requested_at !== null || run.running_since !== null);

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
  /** Parsing stored responses again, read every two seconds while it is under way. */
  reparse: (repository: OverviewRepository) =>
    queryOptions({
      queryKey: overviewKeys.reparse,
      queryFn: () => repository.readReparse(),
      refetchInterval: ({ state }) => (isUnderWay(state.data) ? 2000 : false),
    }),
};
