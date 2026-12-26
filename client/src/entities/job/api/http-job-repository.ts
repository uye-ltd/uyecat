import {
  goalsList,
  jobsCancel,
  jobsContinue,
  jobsCreate,
  jobsEvents,
  jobsFinished,
  jobsMove,
  jobsPause,
  jobsQueue,
  jobsRepeats,
  jobsRunAgain,
  jobsSetRepeat,
  jobsShow,
  previewCandidates,
  previewCost,
} from '@/shared/api';
import type { ApiClient } from '@/shared/api';

import type { JobRepository } from '../model/repository';

/** Job repository backed by `/api/v1/goals`, `/preview` and `/jobs`. */
export function createHttpJobRepository(client: ApiClient): JobRepository {
  const options = { client, throwOnError: true } as const;
  const of = (id: string) => ({ ...options, path: { job_id: id } });
  return {
    goals: async () => (await goalsList(options)).data.items,
    findCandidates: async (goal, sources, query) =>
      (await previewCandidates({ ...options, body: { goal, sources, query } })).data.items,
    price: async (request) => (await previewCost({ ...options, body: request })).data.items,
    create: async (job) => (await jobsCreate({ ...options, body: job })).data,
    queue: async () => (await jobsQueue({ ...options, query: { limit: 500 } })).data,
    finished: async (offset, limit) =>
      (await jobsFinished({ ...options, query: { offset, limit } })).data,
    repeats: async () => (await jobsRepeats({ ...options, query: { limit: 200 } })).data,
    show: async (id) => (await jobsShow(of(id))).data,
    events: async (id) =>
      (await jobsEvents({ ...of(id), query: { after: 0, limit: 1000 } })).data.items,
    move: async (id, before) => (await jobsMove({ ...of(id), body: { before } })).data,
    pause: async (id) => (await jobsPause(of(id))).data,
    resume: async (id) => (await jobsContinue(of(id))).data,
    cancel: async (id) => (await jobsCancel(of(id))).data,
    runAgain: async (id) => (await jobsRunAgain(of(id))).data,
    setRepeat: async (id, repeat) => (await jobsSetRepeat({ ...of(id), body: { repeat } })).data,
  };
}
