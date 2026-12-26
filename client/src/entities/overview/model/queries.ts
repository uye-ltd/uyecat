import { queryOptions } from '@tanstack/react-query';

import { pollAfter } from '@/shared/api';

import type { Notifications, Overview, Reparse } from './overview';
import type { OverviewRepository } from './repository';

/** Query keys of the overview. */
const overviewKeys = {
  all: ['overview'] as const,
  reparse: ['reparse'] as const,
  notifications: ['notifications'] as const,
};

const isUnderWay = (run: Reparse | undefined): boolean =>
  run !== undefined && (run.requested_at !== null || run.running_since !== null);

const isWaiting = (state: Notifications | undefined): boolean =>
  state !== undefined && state.configured && state.pending > 0;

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
  /** Messages to Telegram, read every two seconds while some wait to be sent. */
  notifications: (repository: OverviewRepository) =>
    queryOptions({
      queryKey: overviewKeys.notifications,
      queryFn: () => repository.readNotifications(),
      refetchInterval: ({ state }) => (isWaiting(state.data) ? 2000 : false),
    }),
};
