import type { JobCreate, JobEventOut, JobOut, SourceName, StepOut, SubjectOut } from '@/shared/api';

const HOUR = 3_600_000;

export const jobId = (number: number): string =>
  `00000000-0000-4000-8000-${String(number).padStart(12, '0')}`;

const at = (hours: number) => new Date(Date.now() + hours * HOUR).toISOString();

const subject = (name: string, key: string, url: string): SubjectOut => ({
  key,
  name,
  url,
  detail: '',
  image_url: '',
  followers: null,
  genres: [],
});

function createStep(values: Partial<StepOut> & Pick<StepOut, 'id' | 'source' | 'kind'>): StepOut {
  return {
    sequence: 0,
    target: null,
    unit: 'releases',
    state: 'queued',
    large: false,
    estimated_requests: null,
    done: 0,
    total: null,
    requests: 0,
    wait_reason: null,
    not_before: null,
    stop_request: null,
    counters: {},
    error: null,
    error_kind: null,
    started_at: null,
    finished_at: null,
    task_id: null,
    ...values,
  };
}

function createJob(
  values: Partial<JobOut> & Pick<JobOut, 'id' | 'goal' | 'state' | 'sources' | 'steps'>,
): JobOut {
  return {
    query: '',
    subjects: {},
    depth: null,
    options: {},
    large: false,
    position: 0,
    created_at: at(-2),
    finished_at: null,
    repeat: null,
    next_run_at: null,
    repeat_of: null,
    ...values,
  };
}

/** Invented jobs: one runs, one waits for the Spotify quota, one is queued, two are over. */
export function createJobs(): JobOut[] {
  const label = 'Night Harbour Records';
  return [
    createJob({
      id: jobId(1),
      goal: 'label_releases',
      state: 'running',
      sources: ['spotify', 'discogs'],
      query: label,
      subjects: {
        spotify: subject(label, label, ''),
        discogs: subject(label, '42', 'https://www.discogs.com/label/42'),
      },
      steps: [
        createStep({
          id: 1,
          source: 'spotify',
          kind: 'label',
          state: 'succeeded',
          done: 120,
          total: 120,
          requests: 61,
          estimated_requests: 70,
          counters: { albums: 120, tracks: 910 },
        }),
        createStep({
          id: 2,
          source: 'discogs',
          kind: 'label',
          state: 'running',
          done: 190,
          total: 512,
          requests: 205,
          estimated_requests: 620,
          counters: { releases_fetched: 188, releases_gone: 2 },
        }),
      ],
    }),
    createJob({
      id: jobId(2),
      goal: 'followed_artists',
      state: 'waiting',
      sources: ['spotify'],
      depth: 'releases',
      large: true,
      repeat: 'week',
      steps: [
        createStep({
          id: 3,
          source: 'spotify',
          kind: 'followed_artists',
          unit: 'artists',
          state: 'succeeded',
          done: 214,
          total: 214,
          requests: 5,
        }),
        createStep({
          id: 4,
          source: 'spotify',
          kind: 'deepen',
          sequence: 1,
          unit: 'artists',
          state: 'waiting',
          large: true,
          done: 62,
          total: 214,
          requests: 3900,
          wait_reason: 'quota',
          not_before: at(5),
        }),
      ],
    }),
    createJob({
      id: jobId(3),
      goal: 'artist_releases',
      state: 'queued',
      sources: ['discogs'],
      query: 'Paper Lanterns',
      subjects: {
        discogs: subject('Paper Lanterns', '7', 'https://www.discogs.com/artist/7'),
      },
      steps: [createStep({ id: 5, source: 'discogs', kind: 'artist_catalog' })],
    }),
    createJob({
      id: jobId(4),
      goal: 'artist_releases',
      state: 'failed',
      sources: ['discogs'],
      query: 'Glass Orchard',
      subjects: {
        discogs: subject('Glass Orchard', '9', 'https://www.discogs.com/artist/9'),
      },
      finished_at: at(-1),
      steps: [
        createStep({
          id: 6,
          source: 'discogs',
          kind: 'artist_catalog',
          state: 'failed',
          done: 12,
          total: 40,
          requests: 15,
          error: '404 /artists/1: Resource not found.',
          error_kind: 'not_found',
          finished_at: at(-1),
        }),
      ],
    }),
    createJob({
      id: jobId(5),
      goal: 'bandcamp_account',
      state: 'succeeded',
      sources: ['bandcamp'],
      query: 'https://lowtide.bandcamp.example',
      subjects: {
        bandcamp: subject('Low Tide', 'https://lowtide.bandcamp.example', ''),
      },
      finished_at: at(-20),
      steps: [
        createStep({
          id: 7,
          source: 'bandcamp',
          kind: 'account',
          state: 'succeeded',
          done: 8,
          total: 8,
          requests: 10,
          counters: { releases_fetched: 8 },
        }),
      ],
    }),
  ];
}

const KINDS: Readonly<Record<JobCreate['goal'], StepOut['kind']>> = {
  artist_releases: 'artist_catalog',
  artist_appearances: 'artist_catalog',
  label_releases: 'label',
  followed_artists: 'followed_artists',
  own_playlists: 'my_playlists',
  saved_albums: 'saved_albums',
  saved_tracks: 'saved_tracks',
  playlist: 'playlist',
  bandcamp_account: 'account',
  bandcamp_release: 'release',
};

/** The job the server would queue for a request. */
export function queuedJob(request: JobCreate, number: number): JobOut {
  const { goal, sources, query = '', subjects = {}, depth = null, repeat = null } = request;
  return createJob({
    id: jobId(number),
    goal,
    state: 'queued',
    sources,
    query,
    subjects: Object.fromEntries(
      Object.entries(subjects).map(([source, found]) => [
        source,
        subject(found.name, found.key, found.url ?? ''),
      ]),
    ),
    depth,
    repeat,
    created_at: at(0),
    steps: sources.map((source, index) =>
      createStep({
        id: number * 10 + index,
        source,
        kind: KINDS[goal],
        estimated_requests: request.estimated_requests?.[source] ?? null,
      }),
    ),
  });
}

/** The log of a job, as far as its steps tell it. */
export function eventsOf(job: JobOut): JobEventOut[] {
  const entries: [JobEventOut['kind'], Record<string, unknown>][] = [['created', {}]];
  for (const step of job.steps) {
    const { source, kind, error, error_kind } = step;
    const data = { source, kind, error, error_kind };
    if (step.state === 'waiting') {
      entries.push(['step_waiting', { ...data, reason: step.wait_reason, until: step.not_before }]);
    } else if (step.finished_at !== null) {
      entries.push(['step_finished', { ...data, state: step.state }]);
    }
  }
  return entries.map(([kind, data], index) => ({
    id: index + 1,
    job_id: job.id,
    kind,
    at: job.created_at,
    data,
  }));
}

/** A name as each source would find it: namesakes where there may be some. */
export function candidatesOf(source: SourceName, query: string): SubjectOut[] {
  if (query === 'nobody') {
    return [];
  }
  const name = query === '' ? 'demo' : query;
  const found: Readonly<Record<SourceName, SubjectOut[]>> = {
    spotify: [
      {
        ...subject(name, 'sp-1', 'https://open.spotify.com/artist/sp-1'),
        followers: 184_200,
        genres: ['ambient', 'electronica'],
      },
      {
        ...subject(name, 'sp-2', 'https://open.spotify.com/artist/sp-2'),
        followers: 37,
        genres: ['folk'],
      },
    ],
    discogs: [
      subject(name, '101', 'https://www.discogs.com/artist/101'),
      { ...subject(name, '102', 'https://www.discogs.com/artist/102'), detail: `${name} (2)` },
    ],
    bandcamp: [
      { ...subject(name, 'https://demo.bandcamp.example', ''), detail: 'Lisbon, Portugal' },
    ],
  };
  return found[source];
}
