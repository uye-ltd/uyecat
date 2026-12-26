import type { OverviewOut, SourceOut } from '@/shared/api';

const HOUR = 3_600_000;

/** An invented state of the service: one job runs, another waits for the Spotify quota. */
export function createOverview(now: Date = new Date()): OverviewOut {
  const at = (hours: number) => new Date(now.getTime() + hours * HOUR).toISOString();
  const source = (values: Partial<SourceOut> & Pick<SourceOut, 'source'>): SourceOut => ({
    configured: true,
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
    counts: { total: 3, running: 1, queued: 1, waiting: 1, paused: 0 },
    jobs: [
      {
        id: '00000000-0000-4000-8000-000000000001',
        goal: 'label_releases',
        name: 'Night Harbour Records',
        depth: null,
        state: 'running',
        steps: [
          {
            source: 'discogs',
            state: 'running',
            unit: 'releases',
            done: 190,
            total: 512,
            wait_reason: null,
            not_before: null,
            stop_request: null,
          },
        ],
      },
    ],
    sources: [
      source({
        source: 'spotify',
        login: { logged_in: true, missing_scopes: [] },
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
    attention: [
      {
        kind: 'failed_job',
        message: '3 releases are gone from Discogs.',
        source: 'discogs',
        job_id: '00000000-0000-4000-8000-000000000002',
        goal: 'artist_releases',
        name: 'Paper Lanterns',
      },
    ],
  };
}
