import { http, HttpResponse } from 'msw';

import type {
  CandidatesQuery,
  JobCreate,
  JobList,
  JobMove,
  JobOut,
  JobRepeat,
  JobSpec,
  SourceName,
  StepOut,
} from '@/shared/api';

import { GOALS } from './goals-data';
import { candidatesOf, createJobs, eventsOf, queuedJob } from './jobs-data';
import { problem } from './problem';

const PRICES: Readonly<Record<SourceName, readonly [number | null, boolean, number | null]>> = {
  spotify: [42, false, 60],
  discogs: [1240, true, 1260],
  bandcamp: [null, false, null],
};

const OVER = new Set<JobOut['state']>(['succeeded', 'partial', 'failed', 'cancelled']);

/** The job after its unfinished steps have changed, with the state that follows from them. */
function changed(job: JobOut, change: (step: StepOut) => Partial<StepOut>): JobOut {
  const steps = job.steps.map((step) =>
    OVER.has(step.state) ? step : { ...step, ...change(step) },
  );
  const open = steps.filter((step) => !OVER.has(step.state));
  const live = (['running', 'queued', 'waiting', 'paused'] as const).find((state) =>
    open.some((step) => step.state === state),
  );
  return {
    ...job,
    steps,
    state: live ?? 'cancelled',
    finished_at: live === undefined ? new Date().toISOString() : null,
  };
}

const ACTIONS: Readonly<Record<string, (step: StepOut) => Partial<StepOut>>> = {
  pause: (step) => (step.state === 'running' ? { stop_request: 'pause' } : { state: 'paused' }),
  continue: (step) => ({
    stop_request: null,
    ...(step.state === 'paused' ? { state: 'queued' } : {}),
  }),
  cancel: () => ({ state: 'cancelled', stop_request: null }),
};

/** The jobs of one mock server, which its handlers change. */
export function createJobStore(jobs: JobOut[] = createJobs()) {
  let number = 100;
  return {
    jobs,
    open: () => jobs.filter((job) => !OVER.has(job.state)),
    over: () => jobs.filter((job) => OVER.has(job.state)),
    find: (id: unknown) => jobs.find((job) => job.id === id),
    replace: (next: JobOut) => {
      jobs.splice(
        jobs.findIndex((job) => job.id === next.id),
        1,
        next,
      );
    },
    add: (request: JobCreate) => {
      number += 1;
      const job = queuedJob(request, number);
      jobs.push(job);
      return job;
    },
    move: (id: unknown, before: string | null) => {
      const from = jobs.findIndex((job) => job.id === id);
      const [moved] = jobs.splice(from, 1);
      const to = before === null ? jobs.length : jobs.findIndex((job) => job.id === before);
      if (moved !== undefined) {
        jobs.splice(to, 0, moved);
      }
    },
  };
}

export type JobStore = ReturnType<typeof createJobStore>;

const list = (items: JobOut[], total = items.length): JobList => ({ items, total });

const missing = () => problem(404, 'not_found', 'no job has this id');

/** Handlers of `/goals`, `/preview` and `/jobs` over one store. */
export function createJobHandlers(api: string, store: JobStore) {
  return [
    http.get(`${api}/goals`, () => HttpResponse.json({ items: GOALS })),
    http.post(`${api}/preview/candidates`, async ({ request }) => {
      const { sources, query = '' } = (await request.json()) as CandidatesQuery;
      return HttpResponse.json({
        items: sources.map((source) => ({
          source,
          found: candidatesOf(source, query),
          problem: null,
        })),
      });
    }),
    http.post(`${api}/preview/cost`, async ({ request }) => {
      const { sources } = (await request.json()) as JobSpec;
      return HttpResponse.json({
        items: sources.map((source) => {
          const [requests, atLeast, seconds] = PRICES[source];
          return { source, requests, at_least: atLeast, seconds, problem: null, hidden: false };
        }),
      });
    }),
    http.get(`${api}/jobs`, () => HttpResponse.json(list(store.open()))),
    http.post(`${api}/jobs`, async ({ request }) =>
      HttpResponse.json(store.add((await request.json()) as JobCreate), { status: 201 }),
    ),
    http.get(`${api}/jobs/finished`, ({ request }) => {
      const query = new URL(request.url).searchParams;
      const offset = Number(query.get('offset') ?? 0);
      const over = store.over();
      return HttpResponse.json(
        list(over.slice(offset, offset + Number(query.get('limit') ?? 50)), over.length),
      );
    }),
    http.get(`${api}/jobs/repeats`, () =>
      HttpResponse.json(list(store.jobs.filter((job) => job.repeat !== null))),
    ),
    http.get(`${api}/jobs/:id`, ({ params }) => {
      const job = store.find(params['id']);
      return job === undefined ? missing() : HttpResponse.json(job);
    }),
    http.get(`${api}/jobs/:id/events`, ({ params }) => {
      const job = store.find(params['id']);
      return job === undefined ? missing() : HttpResponse.json({ items: eventsOf(job) });
    }),
    http.post(`${api}/jobs/:id/move`, async ({ params, request }) => {
      store.move(params['id'], ((await request.json()) as JobMove).before);
      return HttpResponse.json(list(store.open()));
    }),
    http.post(`${api}/jobs/:id/run-again`, ({ params }) => {
      const job = store.find(params['id']);
      if (job === undefined) {
        return missing();
      }
      const { goal, sources, query, subjects, depth } = job;
      return HttpResponse.json(store.add({ goal, sources, query, subjects, depth }), {
        status: 201,
      });
    }),
    http.put(`${api}/jobs/:id/repeat`, async ({ params, request }) => {
      const job = store.find(params['id']);
      if (job === undefined) {
        return missing();
      }
      const next = { ...job, repeat: ((await request.json()) as JobRepeat).repeat };
      store.replace(next);
      return HttpResponse.json(next);
    }),
    http.post(`${api}/jobs/:id/:action`, ({ params }) => {
      const job = store.find(params['id']);
      const change = ACTIONS[String(params['action'])];
      if (job === undefined || change === undefined) {
        return missing();
      }
      if (OVER.has(job.state)) {
        return problem(409, 'conflict', `the job is over: ${job.state}`);
      }
      const next = changed(job, change);
      store.replace(next);
      return HttpResponse.json(next);
    }),
  ];
}
