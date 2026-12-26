import { errorWords, jobState } from '@/entities/job';
import type { ErrorKind, JobEvent, JobState, JobStep, SourceId } from '@/entities/job';
import type { SourceState } from '@/entities/overview';
import { formatMoment } from '@/shared/lib/time';
import { sourceName } from '@/shared/ui';

const KINDS: Readonly<Record<JobStep['kind'], string>> = {
  artist_catalog: 'Releases of the artist',
  followed_artists: 'Read the followed artists',
  saved_tracks: 'Read the saved tracks',
  saved_albums: 'Read the saved albums',
  my_playlists: 'Read my playlists',
  playlist: 'Read the playlist',
  deepen: 'Releases of each artist',
  label: 'Releases of the label',
  account: 'Releases of the page',
  release: 'The release',
  artist: 'Releases of the artist',
  catalog_build: 'Catalog build',
};

export const stepName = (step: JobStep): string => KINDS[step.kind];

/** What the user can do about a step that has failed. */
export function advice(source: SourceId, state: SourceState | undefined): string {
  const name = sourceName(source);
  if (state !== undefined && !state.configured) {
    return `The server has no key or token for ${name}. Set it, then run the job again.`;
  }
  if (state?.login && (!state.login.logged_in || state.login.renewal_failed)) {
    return 'Log in to Spotify on the Settings page, then run the job again.';
  }
  return 'Run the job again: what is stored already is not asked for twice.';
}

const REASONS: Readonly<Record<string, string>> = {
  quota: 'the source refused',
  daily_ceiling: 'the daily ceiling',
  retry: 'it failed for now',
};

const text = (value: unknown): string => (typeof value === 'string' ? value : '');

const stateWords = (value: unknown): string => jobState(text(value) as JobState).text.toLowerCase();

const EVENTS: Readonly<Record<JobEvent['kind'], (data: JobEvent['data']) => string>> = {
  created: () => 'Queued',
  step_started: () => 'started',
  step_waiting: (data) =>
    `waits until ${formatMoment(text(data['until']))}: ${REASONS[text(data['reason'])] ?? ''}`,
  step_finished: (data) => {
    const error = text(data['error']);
    const kind = data['error_kind'] as ErrorKind | undefined;
    const why = errorWords(kind, sourceName(text(data['source']) as SourceId)) ?? error;
    return `${stateWords(data['state'])}${error === '' ? '' : `: ${why}`}`;
  },
  paused: () => 'Paused by you',
  continued: () => 'Continued by you',
  cancelled: () => 'Cancelled by you',
  skipped_hidden: () => 'Passed over what you have hidden',
  finished: (data) => `Job ${stateWords(data['state'])}`,
  repeat_changed: (data) => {
    const repeat = text(data['repeat']);
    return repeat === '' ? 'Repeat stopped' : `Repeats every ${repeat}`;
  },
};

/** An entry of the log as a sentence. */
export function eventWords({ kind, data }: JobEvent): string {
  const source = text(data['source']);
  const words = EVENTS[kind](data);
  return source === '' ? words : `${sourceName(source as SourceId)}: ${words}`;
}

const GROUPS: Readonly<Record<string, string>> = {
  album: 'albums',
  single: 'singles and EPs',
  compilation: 'compilations',
  appears_on: 'appearances',
};

const listed = (values: unknown): string =>
  (Array.isArray(values) ? values : [values])
    .map((value) => GROUPS[String(value)] ?? String(value))
    .join(', ');

const FLAGS: Readonly<Record<string, string>> = {
  full_tracks: 'Every track is read for its ISRC',
  refetch: 'What is stored is fetched again',
  exact: 'The label name must match exactly',
  strict: 'Only releases credited to exactly this name',
};

const VALUES: Readonly<Record<string, (value: unknown) => string>> = {
  include_groups: (value) => `Collects ${listed(value)}`,
  scope: (value) =>
    value === 'primary'
      ? 'Releases of the first artist credited'
      : 'Releases of every artist credited',
  year_from: (value) => `From ${String(value)}`,
  year_to: (value) => `Up to ${String(value)}`,
};

/** The options of a job, one sentence for each that says something. */
export function optionWords(chosen: Readonly<Record<string, unknown>>): string[] {
  return Object.entries(chosen).flatMap(([name, value]) => {
    if (value === null || value === false) {
      return [];
    }
    const words = VALUES[name]?.(value) ?? (value === true ? FLAGS[name] : undefined);
    return [words ?? `${name.replaceAll('_', ' ')}: ${JSON.stringify(value).replaceAll('_', ' ')}`];
  });
}
