import { formatCount, formatMoment } from '@/shared/lib/time';

import { isOver } from './job';
import type { Depth, ErrorKind, Goal, Job, JobState, JobStep, SourceId } from './job';

type Tone = 'ok' | 'warning' | 'danger' | 'muted';

/** What the title of a job is made of. */
export interface JobSubject {
  readonly goal: Goal;
  readonly depth: Depth | null;
  /** The subject, empty for a goal about the library. */
  readonly name: string;
}

type Words = (name: string) => string;

// The goals about a set of artists say different things at the two depths.
const ofSet =
  (set: (name: string) => string): ((name: string, depth: Depth | null) => string) =>
  (name, depth) =>
    `${depth === 'listed' ? 'All artists' : 'All releases by the artists'} ${set(name)}`;

const plain =
  (words: Words): ((name: string, depth: Depth | null) => string) =>
  (name) =>
    words(name);

const TITLES: Readonly<Record<Goal, (name: string, depth: Depth | null) => string>> = {
  artist_releases: plain((name) => `All releases by artist ${name}`),
  artist_appearances: plain((name) => `Everything featuring ${name}`),
  label_releases: plain((name) => `All releases on the label ${name}`),
  followed_artists: ofSet(() => 'I follow'),
  own_playlists: ofSet(() => 'in my own playlists'),
  saved_albums: ofSet(() => 'on my saved albums'),
  saved_tracks: ofSet(() => 'on my saved tracks'),
  playlist: ofSet((name) => `in the playlist ${name}`),
  bandcamp_account: plain((name) => `Everything on the Bandcamp page ${name}`),
  bandcamp_release: plain((name) => `One Bandcamp release: ${name}`),
};

/** The wish of a job as a sentence, without its sources. */
export function jobTitle({ goal, depth, name }: JobSubject): string {
  return TITLES[goal](name, depth);
}

/** The sentence of a job as the API describes it in full. */
export function titleOf({ goal, depth, subjects, query }: Job): string {
  return jobTitle({ goal, depth, name: Object.values(subjects)[0]?.name ?? query });
}

const STATES: Readonly<Record<JobState, { readonly text: string; readonly tone: Tone }>> = {
  queued: { text: 'Queued', tone: 'muted' },
  running: { text: 'Running', tone: 'ok' },
  waiting: { text: 'Waiting', tone: 'warning' },
  paused: { text: 'Paused', tone: 'muted' },
  succeeded: { text: 'Finished', tone: 'ok' },
  partial: { text: 'Finished with gaps', tone: 'warning' },
  failed: { text: 'Failed', tone: 'danger' },
  cancelled: { text: 'Cancelled', tone: 'muted' },
};

export const jobState = (state: JobState) => STATES[state];

/** A step as far as its state in words goes. */
export interface StepLike {
  readonly source: SourceId;
  readonly state: JobState;
  readonly unit: string;
  readonly done: number;
  readonly total: number | null;
  readonly wait_reason: JobStep['wait_reason'];
  readonly not_before: string | null;
  readonly stop_request: JobStep['stop_request'];
}

const WAITS: Readonly<Record<NonNullable<JobStep['wait_reason']>, string>> = {
  quota: 'Waiting for quota, continues',
  daily_ceiling: 'Daily ceiling reached, continues',
  retry: 'Failed for now, tries again',
};

const STOPS: Readonly<Record<NonNullable<JobStep['stop_request']>, string>> = {
  pause: 'Pausing at the next safe point',
  cancel: 'Cancelling at the next safe point',
};

function waitingWords({ wait_reason, not_before }: StepLike): string | null {
  return wait_reason === null || not_before === null
    ? null
    : `${WAITS[wait_reason]} ${formatMoment(not_before)}`;
}

/** The state of one step, with what it waits for. */
export function stepStatus(step: StepLike): { readonly text: string; readonly tone: Tone } {
  if (step.stop_request !== null) {
    return { text: STOPS[step.stop_request], tone: 'warning' };
  }
  const words = step.state === 'waiting' ? waitingWords(step) : null;
  return words === null ? STATES[step.state] : { text: words, tone: 'warning' };
}

/** "190 of 512 releases"; the total is not known before the step has looked. */
export function progressText({ done, total, unit }: StepLike): string {
  if (total !== null) {
    return `${formatCount(done)} of ${formatCount(total)} ${unit}`;
  }
  return done === 0 ? 'No count yet' : `${formatCount(done)} ${unit}`;
}

/** The step of each source that counts now: the first unfinished one, else the last. */
export function currentSteps<Step extends StepLike>(steps: readonly Step[]): Step[] {
  const found = new Map<SourceId, Step>();
  for (const step of steps) {
    const before = found.get(step.source);
    if (before === undefined || isOver(before.state)) {
      found.set(step.source, step);
    }
  }
  return [...found.values()];
}

const COUNTERS: Readonly<Record<string, string>> = {
  albums: 'Albums stored',
  albums_skipped: 'Albums already stored',
  albums_missing: 'Albums the source did not give',
  albums_failed: 'Albums that failed',
  tracks: 'Tracks stored',
  tracks_missing: 'Tracks the source did not give',
  releases_found: 'Releases found',
  releases_listed: 'Releases listed',
  releases_fetched: 'Releases stored',
  releases_gone: 'Releases gone from the source',
  releases_failed: 'Releases that failed',
  masters_listed: 'Masters listed',
  playlists_failed: 'Playlists that failed',
};

/** What a counter of a step counts, in words. */
export function counterLabel(key: string): string {
  const words = key.replaceAll('_', ' ');
  return COUNTERS[key] ?? `${words.charAt(0).toUpperCase()}${words.slice(1)}`;
}

const ERRORS: Readonly<Record<Exclude<ErrorKind, 'other'>, (source: string) => string>> = {
  unreachable: (source) => `${source} could not be reached.`,
  source_error: (source) => `${source} failed to answer properly.`,
  quota: (source) => `${source} refused: too many requests.`,
  login: (source) => `${source} did not accept the login or token.`,
  not_found: (source) => `${source} has nothing at this address.`,
  playlists_unread: () => 'Some playlists could not be read.',
  worker_lost: () => 'The worker stopped in the middle of the step.',
  no_progress: () => 'The step made no progress with the requests it was given.',
  earlier_step: () => 'Not run, because an earlier step failed.',
  unexpected: () => 'Something unexpected broke; the server log says more.',
};

/** What went wrong in plain words, or null when only the raw text says it. */
export function errorWords(kind: ErrorKind | null | undefined, source: string): string | null {
  return kind === null || kind === undefined || kind === 'other' ? null : ERRORS[kind](source);
}
