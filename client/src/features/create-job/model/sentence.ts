import type {
  Candidate,
  Depth,
  Goal,
  GoalOption,
  GoalSpec,
  JobRequest,
  Repeat,
  SourceId,
} from '@/entities/job';

/** The value of an option as the form holds it. */
export type OptionValue = boolean | number | string | string[] | null;

/** A job being written. Options go by name and apply to every chosen source that has them. */
export interface Draft {
  readonly goal: Goal;
  readonly depth: Depth | null;
  readonly sources: readonly SourceId[];
  readonly query: string;
  readonly options: Readonly<Record<string, OptionValue>>;
  readonly repeat: Repeat | null;
}

/** The first word of the sentence. */
export type What = 'releases' | 'albums' | 'singles' | 'chosen' | 'everything' | 'artists' | 'one';

const WHAT_LABELS: Readonly<Record<What, string>> = {
  releases: 'All releases',
  albums: 'All albums',
  singles: 'All singles and EPs',
  chosen: 'Chosen releases',
  everything: 'Everything',
  artists: 'All artists',
  one: 'One release',
};

type Relations = readonly (readonly [Goal, string])[];

const SETS_BY: Relations = [
  ['followed_artists', 'by the artists I follow'],
  ['own_playlists', 'by the artists in my own playlists'],
  ['saved_albums', 'by the artists on my saved albums'],
  ['saved_tracks', 'by the artists on my saved tracks'],
  ['playlist', 'by the artists in the playlist'],
];

const RELEASES: Relations = [['artist_releases', 'by artist'], ...SETS_BY];

const RELATIONS: Readonly<Record<What, Relations>> = {
  releases: [['artist_releases', 'by artist'], ['label_releases', 'on the label'], ...SETS_BY],
  albums: RELEASES,
  singles: RELEASES,
  chosen: RELEASES,
  everything: [
    ['artist_appearances', 'featuring artist'],
    ['bandcamp_account', 'on the Bandcamp page'],
  ],
  artists: [
    ['followed_artists', 'I follow'],
    ['own_playlists', 'in my own playlists'],
    ['saved_albums', 'on my saved albums'],
    ['saved_tracks', 'on my saved tracks'],
    ['playlist', 'in the playlist'],
  ],
  one: [['bandcamp_release', 'at the Bandcamp address']],
};

const GROUPS = 'include_groups';
const GROUP_WHATS: Readonly<Partial<Record<What, string>>> = { albums: 'album', singles: 'single' };
// Where the sentence starts and what a goal is given before the user chooses.
const PREFERRED: readonly SourceId[] = ['spotify', 'discogs'];

/** What the sentence says for the subject of a goal. */
export const SUBJECT_LABELS: Readonly<Record<string, string>> = {
  artist: 'Artist name or link',
  label: 'Label name or link',
  playlist: 'Playlist link',
  bandcamp_account: 'Bandcamp page address',
  bandcamp_release: 'Bandcamp release address',
};

/** Whether the goal is about something the user has to name. */
export function needsName(spec: GoalSpec): boolean {
  return spec.subject !== null && spec.subject !== 'me';
}

export function specOf(goals: readonly GoalSpec[], goal: Goal): GoalSpec | undefined {
  return goals.find((spec) => spec.goal === goal);
}

function startSources(spec: GoalSpec, kept: readonly SourceId[]): SourceId[] {
  const able = spec.sources.map(({ source }) => source);
  const still = able.filter((source) => kept.includes(source));
  if (still.length > 0) {
    return still;
  }
  const preferred = able.filter((source) => PREFERRED.includes(source));
  return preferred.length > 0 ? preferred : able;
}

/** The sentence a form starts with. */
export const EMPTY_DRAFT: Draft = {
  goal: 'artist_releases',
  depth: null,
  sources: PREFERRED,
  query: '',
  options: {},
  repeat: null,
};

/** A job filled in elsewhere: what to do, from where, and whom each source was found to know. */
export interface Prefill {
  readonly goal: Goal;
  readonly sources: readonly SourceId[];
  readonly query: string;
  readonly subjects: Partial<Record<SourceId, Subject>>;
}

interface Subject {
  readonly key: string;
  readonly name: string;
  readonly url: string;
}

export function draftOf({ goal, sources, query }: Prefill, spec?: GoalSpec): Draft {
  // A link names no depth: where the goal has them, it asks for the releases.
  const depth = spec !== undefined && spec.depths.length > 0 ? 'releases' : null;
  return { ...EMPTY_DRAFT, goal, sources, query, depth };
}

/** The confirmed subjects of a prefill as candidates of their sources. */
export function knownOf({ subjects }: Prefill): Partial<Record<SourceId, Candidate>> {
  return Object.fromEntries(
    Object.entries(subjects).map(([source, subject]) => [
      source,
      { ...subject, detail: '', image_url: '', followers: null, genres: [] },
    ]),
  );
}

/** The draft moved to another goal; its options start over, and its name stays where it fits. */
export function withGoal(draft: Draft, spec: GoalSpec, before: GoalSpec | undefined): Draft {
  return {
    goal: spec.goal,
    depth: spec.depths.length > 0 ? (draft.depth ?? 'releases') : null,
    sources: startSources(spec, draft.sources),
    query: before?.subject === spec.subject ? draft.query : '',
    options: {},
    repeat: spec.repeatable ? draft.repeat : null,
  };
}

function groupWhat(groups: OptionValue | undefined): What {
  if (groups === undefined) {
    return 'releases';
  }
  const only = Array.isArray(groups) && groups.length === 1 ? groups[0] : undefined;
  if (only === 'album') {
    return 'albums';
  }
  return only === 'single' ? 'singles' : 'chosen';
}

/** The first word of the sentence a draft reads as. */
export function whatOf(draft: Draft): What {
  if (draft.goal === 'artist_appearances' || draft.goal === 'bandcamp_account') {
    return 'everything';
  }
  if (draft.goal === 'bandcamp_release') {
    return 'one';
  }
  return draft.depth === 'listed' ? 'artists' : groupWhat(draft.options[GROUPS]);
}

function offered(what: What, goals: readonly GoalSpec[]): [Goal, string][] {
  return RELATIONS[what].flatMap(([goal, label]) =>
    specOf(goals, goal) === undefined ? [] : [[goal, label] as [Goal, string]],
  );
}

/** The choices of the first word; "Chosen releases" only says what the boxes below have made. */
export function whatOptions(current: What): { value: What; label: string }[] {
  return (Object.keys(WHAT_LABELS) as What[])
    .filter((what) => what !== 'chosen' || current === 'chosen')
    .map((value) => ({ value, label: WHAT_LABELS[value] }));
}

/** The choices of the second word, for the first one. */
export function relationOptions(
  what: What,
  goals: readonly GoalSpec[],
): { value: Goal; label: string }[] {
  return offered(what, goals).map(([value, label]) => ({ value, label }));
}

/** How far a goal goes when this is the first word. */
function depthFor(what: What, spec: GoalSpec): Depth | null {
  if (spec.depths.length === 0) {
    return null;
  }
  return what === 'artists' ? 'listed' : 'releases';
}

/** The draft with another first word; it keeps the second one where the two go together. */
export function withWhat(draft: Draft, what: What, goals: readonly GoalSpec[]): Draft {
  const relations = offered(what, goals);
  const goal = relations.find(([offer]) => offer === draft.goal)?.[0] ?? relations[0]?.[0];
  const spec = goal === undefined ? undefined : specOf(goals, goal);
  if (spec === undefined) {
    return draft;
  }
  const moved = withGoal(draft, spec, specOf(goals, draft.goal));
  const group = GROUP_WHATS[what];
  return {
    ...moved,
    depth: depthFor(what, spec),
    options: group === undefined ? {} : { [GROUPS]: [group] },
  };
}

/** An option of the form, with the chosen sources that have it. */
export interface OptionRow {
  readonly option: GoalOption;
  readonly sources: readonly SourceId[];
}

function applies(option: GoalOption, depth: Depth | null): boolean {
  return option.depth === null || option.depth === depth;
}

/** The options of the chosen sources at the chosen depth, each listed once. */
export function optionRows(draft: Draft, spec: GoalSpec): OptionRow[] {
  const rows = new Map<string, { option: GoalOption; sources: SourceId[] }>();
  for (const { source, options } of spec.sources) {
    if (!draft.sources.includes(source)) {
      continue;
    }
    for (const option of options.filter((found) => applies(found, draft.depth))) {
      const row = rows.get(option.name) ?? { option, sources: [] };
      row.sources.push(source);
      rows.set(option.name, row);
    }
  }
  return [...rows.values()];
}

export function optionValue(draft: Draft, option: GoalOption): OptionValue {
  const value = draft.options[option.name];
  return value === undefined ? option.default : value;
}

function chosenOptions(draft: Draft, spec: GoalSpec, sources: readonly SourceId[]) {
  return Object.fromEntries(
    spec.sources
      .filter(({ source }) => sources.includes(source))
      .map(({ source, options }) => [
        source,
        Object.fromEntries(
          options.flatMap((option) => {
            const value = draft.options[option.name];
            return value === undefined || !applies(option, draft.depth)
              ? []
              : [[option.name, value]];
          }),
        ),
      ]),
  );
}

/** The sources a job can be made with: those that have a confirmed subject, where one is needed. */
export function includedSources(
  draft: Draft,
  spec: GoalSpec,
  chosen: Readonly<Partial<Record<SourceId, Candidate>>>,
): SourceId[] {
  return draft.sources.filter((source) => spec.subject === null || chosen[source] !== undefined);
}

/** The request the server prices and queues. */
export function toRequest(
  draft: Draft,
  spec: GoalSpec,
  chosen: Readonly<Partial<Record<SourceId, Candidate>>>,
): JobRequest {
  const sources = includedSources(draft, spec, chosen);
  const subjects = Object.fromEntries(
    sources.flatMap((source) => {
      const subject = chosen[source];
      return subject === undefined
        ? []
        : [[source, { key: subject.key, name: subject.name, url: subject.url }]];
    }),
  );
  return {
    goal: draft.goal,
    sources,
    query: draft.query.trim(),
    subjects,
    depth: draft.depth,
    options: chosenOptions(draft, spec, sources),
  };
}

/** What candidates were looked for: they are of no use once this has changed. */
export function searchKey(draft: Draft): string {
  return JSON.stringify([draft.goal, draft.sources, draft.query.trim()]);
}
