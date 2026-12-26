import type { JobOut, OverviewOut, SourceOut } from '@/shared/api';

import { createJobs } from './jobs-data';

const HOUR = 3_600_000;

const OPEN = new Set<JobOut['state']>(['running', 'queued', 'waiting', 'paused']);

const nameOf = (job: JobOut): string => Object.values(job.subjects)[0]?.name ?? '';

function queueOf(jobs: readonly JobOut[]): Pick<OverviewOut, 'counts' | 'jobs'> {
  const open = jobs.filter((job) => OPEN.has(job.state));
  const count = (state: JobOut['state']) => open.filter((job) => job.state === state).length;
  return {
    counts: {
      total: open.length,
      running: count('running'),
      queued: count('queued'),
      waiting: count('waiting'),
      paused: count('paused'),
    },
    jobs: open.map((job) => ({
      id: job.id,
      goal: job.goal,
      depth: job.depth,
      name: nameOf(job),
      state: job.state,
      steps: job.steps.map((step) => ({
        source: step.source,
        state: step.state,
        unit: step.unit,
        done: step.done,
        total: step.total,
        wait_reason: step.wait_reason,
        not_before: step.not_before,
        stop_request: step.stop_request,
      })),
    })),
  };
}

/** An invented state of the service: one job runs, another waits for the Spotify quota. */
export function createOverview(
  jobs: readonly JobOut[] = createJobs(),
  now: Date = new Date(),
): OverviewOut {
  const at = (hours: number) => new Date(now.getTime() + hours * HOUR).toISOString();
  const source = (values: Partial<SourceOut> & Pick<SourceOut, 'source'>): SourceOut => ({
    configured: true,
    missing_variables: [],
    login: null,
    requests_24h: 0,
    large_requests_24h: 0,
    daily_ceiling: null,
    waiting: [],
    running: null,
    queued_steps: 0,
    ...values,
  });
  return {
    generated_at: now.toISOString(),
    poll_after_seconds: 2,
    ...queueOf(jobs),
    sources: [
      source({
        source: 'spotify',
        login: { logged_in: true, missing_scopes: [], renewal_failed: false },
        requests_24h: 4120,
        large_requests_24h: 3900,
        daily_ceiling: 5000,
        waiting: [{ reason: 'quota', until: at(5), endpoint: 'albums' }],
        queued_steps: 2,
      }),
      source({
        source: 'discogs',
        requests_24h: 1906,
        large_requests_24h: 1700,
        running: {
          job_id: '00000000-0000-4000-8000-000000000001',
          step_id: 1,
          kind: 'label',
          unit: 'releases',
          done: 190,
          total: 512,
        },
      }),
      source({ source: 'bandcamp', requests_24h: 212 }),
    ],
    build: {
      built_at: at(-3),
      due: true,
      reasons: ['sources'],
      requested_at: null,
      running_since: null,
      finished_at: at(-3),
      error: null,
      next_at: at(21),
    },
    attention: jobs
      .filter((job) => job.state === 'failed')
      .map((job) => ({
        kind: 'failed_job',
        message: job.steps.find((step) => step.state === 'failed')?.error ?? 'failed',
        error_kind: job.steps.find((step) => step.state === 'failed')?.error_kind ?? null,
        source: job.sources[0] ?? null,
        job_id: job.id,
        goal: job.goal,
        name: nameOf(job),
      })),
  };
}
