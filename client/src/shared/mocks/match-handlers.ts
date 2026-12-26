import { http, HttpResponse } from 'msw';

import type {
  CatalogKind,
  DecidedOut,
  DecisionIn,
  MatchSideOut,
  SideOut,
  SuggestionOut,
} from '@/shared/api';

import { createStatistics } from './collection-data';
import { page } from './page';
import { problem } from './problem';

const FETCHED = '2026-12-01T08:00:00Z';

function side(key: string): SideOut {
  const discogs = key.startsWith('discogs:');
  return {
    key,
    url: `https://example.org/${key.replace(':', '/')}`,
    name: discogs ? 'Low Tide (2)' : 'Low Tide',
    artists: 'Glass Orchard',
    year: 2025,
    fetched_at: discogs ? FETCHED : null,
  };
}

function detail(key: string): MatchSideOut {
  const { name, fetched_at } = side(key);
  return {
    sources: [key.startsWith('discogs:') ? 'discogs' : 'spotify'],
    discogs_fetched_at: fetched_at,
    entry_id: 1,
    name: name ?? key,
    releases: 2,
    sample: [
      { id: 101, title: 'Slow Weather', type: 'single', year: 2025, artists: 'Glass Orchard' },
    ],
    artists: ['Glass Orchard'],
    labels: ['Night Harbour Records'],
    countries: key.startsWith('discogs:') ? ['Norway'] : [],
    formats: [],
    barcodes: [],
    type: null,
    year: 2025,
    editions: 0,
    tracks: [],
  };
}

const suggestion = (kind: CatalogKind, place: number, confidence: number): SuggestionOut => ({
  kind,
  first: side(`spotify:${kind}-${String(place)}`),
  second: side(`discogs:${kind}-${String(place)}`),
  method: 'name',
  confidence,
});

const SUGGESTIONS: readonly SuggestionOut[] = [
  suggestion('artist', 1, 0.9),
  suggestion('artist', 2, 0.8),
  suggestion('label', 3, 0.7),
  suggestion('release', 4, 0.6),
];

/** Suggestions and the decisions about them, over a store of their own. */
export function createMatchHandlers(api: string, catalog: { requestedAt: string | null }) {
  let decisions: DecidedOut[] = [];
  const build = () => ({
    ...createStatistics().build,
    due: decisions.length > 0,
    requested_at: catalog.requestedAt,
  });
  const same = (one: DecidedOut, kind: string, first: string, second: string) =>
    one.kind === kind && one.first.key === first && one.second.key === second;
  const ofKind = <Row extends { kind: CatalogKind }>(
    rows: readonly Row[],
    query: URLSearchParams,
  ) => rows.filter((row) => query.get('kind') === null || row.kind === query.get('kind'));
  return [
    http.get(`${api}/matches`, ({ request }) => {
      const query = new URL(request.url).searchParams;
      const open = SUGGESTIONS.filter(
        ({ kind, first, second }) =>
          !decisions.some((one) => same(one, kind, first.key, second.key)),
      );
      const found = ofKind(open, query);
      return HttpResponse.json({ ...page(found, query), total: found.length });
    }),
    http.get(`${api}/matches/side`, ({ request }) => {
      const key = new URL(request.url).searchParams.get('key') ?? '';
      return key === ''
        ? problem(404, 'not_found', 'not in the catalog')
        : HttpResponse.json(detail(key));
    }),
    http.get(`${api}/matches/decisions`, ({ request }) => {
      const query = new URL(request.url).searchParams;
      return HttpResponse.json(page(ofKind(decisions, query), query));
    }),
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
    http.post(`${api}/catalog/build`, () => {
      catalog.requestedAt = new Date().toISOString();
      return HttpResponse.json(build(), { status: 202 });
    }),
  ];
}
