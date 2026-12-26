import { http, HttpResponse } from 'msw';

import type { DecidedOut, DecisionIn, ReleaseOut, SideOut } from '@/shared/api';

import { createStatistics } from './collection-data';
import { page } from './page';
import { problem } from './problem';
import {
  createAllReleases,
  createRawRecords,
  createReleaseDetail,
  createTrackDetail,
  createTracks,
} from './records-data';

const ORDERS: Readonly<Record<string, (a: ReleaseOut, b: ReleaseOut) => number>> = {
  name: (a, b) => a.title.localeCompare(b.title),
  year: (a, b) => (b.year ?? 0) - (a.year ?? 0),
  added: (a, b) => b.added_at.localeCompare(a.added_at),
};

const matching = (q: string, text: string) => text.toLowerCase().includes(q.toLowerCase());

const FILTERS: readonly (readonly [string, (one: ReleaseOut, value: string) => boolean])[] = [
  ['q', (one, value) => matching(value, one.title)],
  ['type', (one, value) => one.type === value],
  ['source', (one, value) => one.sources.includes(value as 'spotify')],
  ['saved', (one, value) => String(one.saved) === value],
  // Nothing of the invented catalog has left the library.
  ['saved_before', () => false],
  ['year_from', (one, value) => (one.year ?? 0) >= Number(value)],
  ['year_to', (one, value) => (one.year ?? 0) <= Number(value)],
];

const missing = () => problem(404, 'not_found', 'not in the catalog');

/** All releases, filtered and ordered as asked; those of an artist or label are elsewhere. */
export function listReleases(releases: readonly ReleaseOut[], query: URLSearchParams) {
  const found = FILTERS.reduce(
    (left, [name, matches]) => {
      const value = query.get(name);
      return value === null ? left : left.filter((one) => matches(one, value));
    },
    [...releases],
  );
  return page(found.sort(ORDERS[query.get('sort') ?? 'name']), query);
}

const side = (key: string): SideOut => ({
  key,
  url: null,
  name: 'Low Tide',
  artists: 'Glass Orchard',
  year: 2025,
  fetched_at: null,
});

const build = () => ({ ...createStatistics().build, due: true });

/** Decisions about matches over a store of their own. */
function createDecisionHandlers(api: string) {
  let decisions: DecidedOut[] = [];
  const same = (one: DecidedOut, kind: string, first: string, second: string) =>
    one.kind === kind && one.first.key === first && one.second.key === second;
  return [
    http.get(`${api}/matches/decisions`, () =>
      HttpResponse.json({ items: decisions, next_cursor: null }),
    ),
    http.post(`${api}/matches/decisions`, async ({ request }) => {
      const { kind, first, second, decision } = (await request.json()) as DecisionIn;
      decisions = [
        {
          kind,
          first: side(first),
          second: side(second),
          decision,
          decided_at: new Date().toISOString(),
          applied: false,
        },
        ...decisions.filter((one) => !same(one, kind, first, second)),
      ];
      return HttpResponse.json({
        kind,
        first,
        second,
        decision,
        change: 'recorded',
        build: build(),
      });
    }),
    http.delete(`${api}/matches/decisions`, ({ request }) => {
      const query = new URL(request.url).searchParams;
      const kind = query.get('kind') ?? 'release';
      const first = query.get('first') ?? '';
      const second = query.get('second') ?? '';
      decisions = decisions.filter((one) => !same(one, kind, first, second));
      return HttpResponse.json({
        kind,
        first,
        second,
        decision: null,
        change: 'removed',
        build: build(),
      });
    }),
  ];
}

/** Handlers of releases, tracks, stored records and the decisions about them. */
export function createRecordHandlers(api: string) {
  const releases = createAllReleases();
  const tracks = createTracks();
  return [
    http.get(`${api}/releases/:id`, ({ params }) => {
      const found = releases.find((one) => one.id === Number(params['id']));
      return found === undefined ? missing() : HttpResponse.json(createReleaseDetail(found));
    }),
    http.get(`${api}/tracks`, ({ request }) => {
      const query = new URL(request.url).searchParams;
      const q = query.get('q') ?? '';
      return HttpResponse.json(
        page(
          tracks.filter((one) => matching(q, one.title)),
          query,
        ),
      );
    }),
    http.get(`${api}/tracks/:id`, ({ params }) => {
      const found = tracks.find((one) => one.id === Number(params['id']));
      return found === undefined ? missing() : HttpResponse.json(createTrackDetail(found));
    }),
    http.get(`${api}/records`, ({ request }) => {
      const key = new URL(request.url).searchParams.get('key') ?? '';
      return HttpResponse.json({ key, items: createRawRecords(key) });
    }),
    ...createDecisionHandlers(api),
  ];
}
