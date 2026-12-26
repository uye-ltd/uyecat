import type {
  CollaboratorPage,
  CompletenessOut,
  EntryDetailOut,
  EntryOut,
  LabelArtistPage,
  LibraryRelationOut,
  LinkOut,
  NamedOut,
  ReleaseOut,
  SourceCoverageOut,
} from '@/shared/api';

import { NO_MARKS } from './curation-handlers';

// An invented catalog. Artist 1 and label 1 are told in full; the rest only fill the lists.

const DAY = 86_400_000;
const NOTHING: LibraryRelationOut = {
  followed: false,
  saved_albums: 0,
  saved_tracks: 0,
  followed_before: false,
  saved_albums_before: 0,
  saved_tracks_before: 0,
};

type Source = NamedOut['sources'][number];
const SOURCES: readonly Source[] = ['spotify', 'discogs', 'bandcamp'];

const at = (now: Date, days: number) => new Date(now.getTime() - days * DAY).toISOString();

function coverage(state: SourceCoverageOut['state'], source: Source): SourceCoverageOut {
  const listed = state === 'partial' || state === 'complete' ? 12 : null;
  const missing = state === 'partial' ? 4 : 0;
  return {
    source,
    state,
    stored: state === 'unlinked' ? 0 : 12 - (state === 'partial' ? missing : 0),
    listed,
    missing: listed === null ? null : missing,
    known: state === 'unlinked' ? 0 : 12,
  };
}

function entry(
  now: Date,
  id: number,
  name: string,
  sources: readonly Source[],
  library: Partial<LibraryRelationOut> = {},
): EntryOut {
  const states = SOURCES.map((source): SourceCoverageOut => {
    if (!sources.includes(source)) {
      return coverage('unlinked', source);
    }
    const state = source === 'spotify' ? (id % 3 === 0 ? 'complete' : 'partial') : 'unknown';
    return coverage(state, source);
  });
  const collected = states.some(({ state }) => state === 'complete') ? 'all' : 'some';
  return {
    entry: {
      id,
      name,
      sources: [...sources],
      discogs_fetched_at: sources.includes('discogs') ? at(now, 2) : null,
    },
    added_at: at(now, id),
    marks: NO_MARKS,
    releases: 70 - id,
    collected,
    library: { ...NOTHING, ...library },
    coverage: states,
  };
}

const numbered = (place: number) => String(place).padStart(2, '0');

export function createArtists(now: Date = new Date()): EntryOut[] {
  return [
    entry(now, 1, 'Glass Orchard', SOURCES, { followed: true, saved_tracks: 3 }),
    entry(now, 2, 'Night Choir', ['bandcamp'], { saved_albums: 1 }),
    entry(now, 3, 'Paper Lanterns', ['spotify', 'discogs'], { followed_before: true }),
    ...Array.from({ length: 60 }, (_, place) =>
      entry(now, place + 4, `Test Ensemble ${numbered(place + 1)}`, ['spotify']),
    ),
  ];
}

export function createLabels(now: Date = new Date()): EntryOut[] {
  return [
    entry(now, 1, 'Night Harbour Records', ['discogs', 'bandcamp'], { saved_albums: 2 }),
    entry(now, 2, 'Quiet Field', ['spotify']),
  ];
}

function record(
  now: Date,
  kind: 'artist' | 'label',
  key: string,
  name: string,
  method: string,
): LinkOut {
  const source = key.split(':')[0] ?? '';
  return {
    key,
    kind,
    name,
    method,
    status: 'auto',
    confidence: 1,
    matched: null,
    decide: null,
    url: `https://example.com/${source}/${kind}`,
    fetched_at: at(now, 3),
    first_seen_at: at(now, 30),
    tasks:
      source === 'spotify'
        ? [
            {
              id: '7',
              kind: 'walk_artist',
              role: 'walked',
              first_seen_at: at(now, 30),
              last_seen_at: at(now, 3),
            },
          ]
        : [],
  };
}

const stateOf = (source: Source, linked: boolean): CompletenessOut['state'] => {
  if (!linked) {
    return 'unlinked';
  }
  const states = { spotify: 'partial', discogs: 'not_collected', bandcamp: 'unknown' } as const;
  return states[source];
};

const releaseCounts = (linked: boolean) => ({
  releases_stored: linked ? 8 : null,
  releases_known: linked ? 8 : 0,
});

function sourceCompleteness(
  { entry: { id, name, sources } }: EntryOut,
  source: Source,
  now: Date,
): CompletenessOut {
  const linked = sources.includes(source);
  const state = stateOf(source, linked);
  const partial = state === 'partial';
  const job = {
    goal: 'artist_releases' as const,
    query: name,
    sources: [source],
    subjects: { [source]: { key: String(id), name, url: `https://example.com/${source}/artist` } },
  };
  return {
    source,
    state,
    key: linked ? `${source}:${String(id)}` : null,
    collected_at: partial ? at(now, 3) : null,
    releases_listed: partial ? 12 : null,
    releases_missing: partial ? 4 : null,
    ...releaseCounts(linked),
    job: partial || state === 'not_collected' ? job : null,
  };
}

export function createArtistDetail(entryOut: EntryOut, now: Date = new Date()): EntryDetailOut {
  const { id, name, sources } = entryOut.entry;
  return {
    entry: entryOut.entry,
    added_at: entryOut.added_at,
    library: entryOut.library,
    appearances: id === 1 ? 1 : 0,
    release_counts: id === 1 ? { album: 2, single: 1 } : {},
    completeness: SOURCES.map((source) => sourceCompleteness(entryOut, source, now)),
    links: sources.map((source) =>
      record(
        now,
        'artist',
        `${source}:${String(id)}`,
        name,
        source === 'spotify' ? 'origin' : 'name',
      ),
    ),
  };
}

export function createLabelDetail(entryOut: EntryOut, now: Date = new Date()): EntryDetailOut {
  const { id, name, sources } = entryOut.entry;
  return {
    entry: entryOut.entry,
    added_at: entryOut.added_at,
    library: entryOut.library,
    appearances: 0,
    release_counts: {},
    completeness: sources.map((source) => ({
      source,
      state: 'unknown',
      key: `${source}:${String(id)}`,
      collected_at: null,
      releases_listed: null,
      releases_missing: null,
      releases_stored: 4,
      releases_known: 4,
      job: null,
    })),
    links: sources.map((source) =>
      record(now, 'label', `${source}:${String(id)}`, name, 'shared_release'),
    ),
  };
}

/** The releases of artist 1 or label 1; `appearance` is the one it is only heard on. */
export function createCatalogReleases(
  role: 'main' | 'appearance',
  now: Date = new Date(),
): ReleaseOut[] {
  const [first] = createArtists(now);
  const artists = first === undefined ? [] : [first.entry];
  const release = (
    id: number,
    title: string,
    type: ReleaseOut['type'],
    year: number,
  ): ReleaseOut => ({
    id,
    title,
    type,
    year,
    added_at: at(now, id),
    editions: 2,
    saved: id === 101,
    sources: ['spotify', 'discogs'],
    discogs_fetched_at: at(now, 2),
    artists,
    marks: NO_MARKS,
  });
  return role === 'appearance'
    ? [release(104, 'Borrowed Light', 'compilation', 2024)]
    : [
        release(101, 'Low Tide', 'album', 2025),
        release(102, 'Slow Weather', 'single', 2023),
        release(103, 'First Frost', 'album', 2021),
      ];
}

export function createCollaborators(now: Date = new Date()): CollaboratorPage {
  return {
    items: createArtists(now)
      .slice(1, 3)
      .map((found) => ({ entry: found.entry, shared_releases: 2, shared_tracks: 5 })),
    next_cursor: null,
  };
}

export function createLabelArtists(now: Date = new Date()): LabelArtistPage {
  return {
    items: createArtists(now)
      .slice(0, 2)
      .map((found) => ({ entry: found.entry, releases: 3 })),
    next_cursor: null,
  };
}
