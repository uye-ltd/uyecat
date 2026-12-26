import type {
  LinkOut,
  RawRecordOut,
  ReleaseDetailOut,
  ReleaseOut,
  TrackDetailOut,
  TrackOut,
} from '@/shared/api';

import { createArtists, createCatalogReleases, createLabels } from './catalog-data';
import { createReleases } from './collection-data';
import { NO_MARKS } from './curation-handlers';

// Invented releases and tracks. Release 101 and track 1 are told in full; the rest fill the lists.

const DAY = 86_400_000;
const at = (now: Date, days: number) => new Date(now.getTime() - days * DAY).toISOString();

// A picture that needs no other host: the tests reach none.
export const COVER =
  'data:image/svg+xml,%3Csvg xmlns="http://www.w3.org/2000/svg" width="4" height="4"%3E%3Crect width="4" height="4" fill="%23567"/%3E%3C/svg%3E';

/** All releases of the catalog: the named ones and enough others to fill a second page. */
export function createAllReleases(now: Date = new Date()): ReleaseOut[] {
  const named = [
    ...createCatalogReleases('main', now),
    ...createCatalogReleases('appearance', now),
    ...createReleases(now),
  ];
  const filler = Array.from({ length: 60 }, (_, place): ReleaseOut => ({
    id: place + 201,
    title: `Test Pressing ${String(place + 1).padStart(2, '0')}`,
    type: place % 2 === 0 ? 'album' : 'single',
    year: 1970 + (place % 40),
    added_at: at(now, place + 10),
    artists: [],
    editions: 1,
    saved: false,
    sources: ['spotify'],
    discogs_fetched_at: null,
    marks: NO_MARKS,
  }));
  return [...named, ...filler];
}

function link(
  now: Date,
  kind: 'group' | 'release',
  key: string,
  method: string,
  matched: string | null = null,
  status = 'auto',
): LinkOut {
  return {
    kind,
    key,
    name: 'Low Tide',
    url: `https://example.com/${key}`,
    fetched_at: at(now, 3),
    first_seen_at: at(now, 30),
    tasks: [],
    method,
    confidence: status === 'pending' ? 0.6 : 1,
    status,
    matched,
    decide: matched === null ? null : { kind, first: key, second: matched },
  };
}

const track = (
  position: number,
  title: string,
  trackId: number | null,
  isrc: string | null,
  guests: readonly string[] = [],
) => ({
  position,
  number: `1-${String(position)}`,
  title,
  duration_ms: isrc === null ? null : 185_000,
  isrc,
  artists: [{ id: 1, name: 'Glass Orchard' }, ...guests.map((name) => ({ id: 2, name }))],
  track_id: trackId,
  spotify_id: trackId === null ? null : `track${String(trackId)}`,
});

export function createReleaseDetail(release: ReleaseOut, now: Date = new Date()): ReleaseDetailOut {
  const [label] = createLabels(now);
  const full = release.id === 101;
  const edition = (id: number, country: string | null, sources: ReleaseOut['sources']) => ({
    id,
    title: release.title,
    year: release.year,
    released: release.year === null ? null : `${String(release.year)}-03-01`,
    barcode: '0000000000017',
    country,
    formats: ['Vinyl', 'LP'],
    popularity: null,
    cover_url: id === 1001 ? COVER : null,
    buy_url: null,
    tags: ['ambient'],
    added_at: release.added_at,
    labels:
      label === undefined
        ? []
        : [{ label: label.entry, catno: 'NH001', source: 'discogs' as const }],
    sources,
    discogs_fetched_at: sources.includes('discogs') ? at(now, 2) : null,
  });
  return {
    release,
    appearances: full
      ? createArtists(now)
          .slice(1, 2)
          .map(({ entry }) => entry)
      : [],
    editions: full
      ? [
          {
            ...edition(1001, 'UK', ['spotify', 'discogs']),
            records: [
              {
                key: 'spotify:lowtide',
                url: 'https://example.com/spotify/lowtide',
                fetched_at: at(now, 3),
                tracks: [
                  track(1, 'Tidewater', 1, 'ZZAAA2600001'),
                  track(2, 'Salt Marsh', 2, 'ZZAAA2600002', ['Night Choir']),
                ],
                credits: [],
              },
              {
                key: 'discogs:501',
                url: 'https://example.com/discogs/501',
                fetched_at: at(now, 2),
                tracks: [track(1, 'Tidewater', null, null)],
                credits: [{ name: 'M. Example', role: 'Mixed By', tracks: '1 to 2' }],
              },
            ],
          },
          {
            ...edition(1002, null, ['bandcamp']),
            records: [
              {
                key: 'bandcamp:album:9',
                url: 'https://example.com/bandcamp/low-tide',
                fetched_at: null,
                tracks: [],
                credits: [],
              },
            ],
          },
        ]
      : [],
    links: full
      ? [
          link(now, 'group', 'spotify:lowtide', 'origin'),
          link(now, 'group', 'discogs:master:50', 'artist_title_year', 'spotify:lowtide'),
          link(now, 'release', 'spotify:lowtide', 'origin'),
          link(now, 'release', 'discogs:501', 'barcode', 'spotify:lowtide'),
          link(now, 'release', 'bandcamp:album:9', 'name', 'spotify:lowtide', 'pending'),
        ]
      : [],
  };
}

export function createRawRecords(key: string, now: Date = new Date()): RawRecordOut[] {
  return [
    {
      endpoint: key.startsWith('discogs:') ? 'releases' : 'albums',
      fetched_at: at(now, 3),
      size: 64,
      data: { id: key, title: 'Low Tide' },
      truncated: false,
    },
  ];
}

export function createTracks(now: Date = new Date()): TrackOut[] {
  return Array.from({ length: 60 }, (_, place): TrackOut => ({
    id: place + 1,
    source: 'spotify',
    title: place === 0 ? 'Tidewater' : `Test Take ${String(place).padStart(2, '0')}`,
    artists: ['Glass Orchard'],
    duration_ms: 185_000,
    isrc: `ZZAAA26${String(place + 1).padStart(5, '0')}`,
    explicit: false,
    year: 2025,
    release_title: 'Low Tide',
    cover_url: null,
    added_at: at(now, place),
    marks: NO_MARKS,
  }));
}

export function createTrackDetail(found: TrackOut, now: Date = new Date()): TrackDetailOut {
  const [artist] = createArtists(now);
  return {
    track: found,
    artist_entries: artist === undefined ? [] : [artist.entry],
    tags: ['ambient'],
    labels: ['Night Harbour Records'],
    sources: [
      {
        key: 'spotify:tidewater',
        method: 'origin',
        url: 'https://example.com/spotify/tidewater',
        fetched_at: at(now, 3),
      },
      { key: 'bandcamp:track:7', method: 'isrc', url: null, fetched_at: null },
    ],
    appearances: [
      {
        source: 'spotify',
        release_key: 'lowtide',
        release_id: 1001,
        group_id: 101,
        title: 'Low Tide',
        type: 'album',
        released: '2025-03-01',
        position: 1,
        disc_number: 1,
        track_number: 1,
        cover_url: COVER,
        url: 'https://example.com/spotify/lowtide',
      },
    ],
  };
}
