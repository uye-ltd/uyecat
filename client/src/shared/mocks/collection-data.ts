import type { ReleaseOut, StatisticsOut } from '@/shared/api';

import { NO_MARKS } from './curation-handlers';

const HOUR = 3_600_000;

/** Invented releases, the latest first. */
export function createReleases(now: Date = new Date()): ReleaseOut[] {
  const at = (hours: number) => new Date(now.getTime() - hours * HOUR).toISOString();
  const release = (
    id: number,
    artist: string,
    title: string,
    type: ReleaseOut['type'],
    source: ReleaseOut['sources'][number],
  ): ReleaseOut => {
    const fetched = source === 'discogs' ? at(id) : null;
    return {
      id,
      title,
      type,
      year: 2026,
      added_at: at(id),
      editions: 1,
      saved: false,
      sources: [source],
      discogs_fetched_at: fetched,
      artists: [{ id, name: artist, sources: [source], discogs_fetched_at: fetched }],
      marks: NO_MARKS,
    };
  };
  return [
    release(1, 'Glass Orchard', 'Slow Weather', 'single', 'spotify'),
    release(2, 'Night Choir', 'Harbour Songs', 'album', 'bandcamp'),
    release(3, 'Paper Lanterns', 'Field Notes', 'compilation', 'discogs'),
  ];
}

export function createStatistics(): StatisticsOut {
  return {
    database_bytes: 11_400_000_000,
    entries: { artists: 12_412, labels: 940, releases: 41_906, tracks: 291_830 },
    records: {
      artist: { spotify: 9800, discogs: 4100, bandcamp: 350 },
      group: { spotify: 38_000, discogs: 9000, bandcamp: 1200 },
    },
    added: {
      artist: { last_7_days: 41, last_30_days: 390 },
      label: { last_7_days: 3, last_30_days: 12 },
      group: { last_7_days: 160, last_30_days: 1204 },
    },
    schemas: [
      { name: 'spotify', rows: 2_400_000, bytes: 7_100_000_000 },
      { name: 'catalog', rows: 900_000, bytes: 4_300_000_000 },
    ],
    tables: [
      { schema: 'catalog', name: 'artists', rows: 12_400, bytes: 9_000_000 },
      { schema: 'spotify', name: 'tracks', rows: null, bytes: 4_000_000_000 },
    ],
    build: {
      built_at: null,
      due: false,
      reasons: [],
      requested_at: null,
      running_since: null,
      finished_at: null,
      error: null,
      next_at: null,
    },
  };
}
