import { keepPreviousData, queryOptions } from '@tanstack/react-query';

import { isOver } from './job';
import type { Job, JobState } from './job';
import type { JobRepository } from './repository';

const BUSY_MS = 2000;
const IDLE_MS = 30_000;

/** Asks again soon while a job of the answer runs or can run. */
function pollWhileMoving(states: readonly JobState[]): number {
  return states.some((state) => state === 'running' || state === 'queued') ? BUSY_MS : IDLE_MS;
}

const all = ['jobs'] as const;

/** The queries of jobs; every key starts with `all`, which a mutation invalidates. */
export const jobQueries = {
  all,
  goals: (repository: JobRepository) =>
    queryOptions({
      // Not a job: a change of the queue does not change it.
      queryKey: ['goals'],
      queryFn: () => repository.goals(),
      staleTime: Number.POSITIVE_INFINITY,
    }),
  queue: (repository: JobRepository) =>
    queryOptions({
      queryKey: [...all, 'queue'],
      queryFn: () => repository.queue(),
      refetchInterval: (query) =>
        pollWhileMoving((query.state.data?.items ?? []).map((job) => job.state)),
      staleTime: BUSY_MS,
    }),
  finished: (repository: JobRepository, offset: number, limit: number) =>
    queryOptions({
      queryKey: [...all, 'finished', offset, limit],
      queryFn: () => repository.finished(offset, limit),
      refetchInterval: IDLE_MS,
      placeholderData: keepPreviousData,
    }),
  repeats: (repository: JobRepository) =>
    queryOptions({
      queryKey: [...all, 'repeats'],
      queryFn: () => repository.repeats(),
      refetchInterval: IDLE_MS,
    }),
  detail: (repository: JobRepository, id: string) =>
    queryOptions({
      queryKey: [...all, 'detail', id],
      queryFn: () => repository.show(id),
      refetchInterval: (query) => {
        const job: Job | undefined = query.state.data;
        return job === undefined || isOver(job.state) ? IDLE_MS : pollWhileMoving([job.state]);
      },
      staleTime: BUSY_MS,
    }),
  events: (repository: JobRepository, id: string, moving: boolean) =>
    queryOptions({
      queryKey: [...all, 'events', id],
      queryFn: () => repository.events(id),
      refetchInterval: moving ? BUSY_MS : IDLE_MS,
    }),
};
