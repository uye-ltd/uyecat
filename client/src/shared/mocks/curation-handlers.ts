import { http, HttpResponse } from 'msw';

import type {
  CurationKind,
  KindCountsOut,
  MarksOut,
  OwnIn,
  OwnOut,
  SummaryOut,
} from '@/shared/api';

import { problem } from './problem';

const NOTHING: OwnOut = {
  favourite: false,
  hidden: false,
  note: '',
  noted_at: null,
  tags: [],
};

export const NO_MARKS: MarksOut = { favourite: false, hidden: false, noted: false, tags: [] };

const fold = (tag: string) => tag.trim().toLowerCase();

const PLURALS = { artist: 'artists', label: 'labels', group: 'releases', track: 'tracks' } as const;

export type OwnStore = ReturnType<typeof createOwnStore>;

/** What the user says of the invented catalog, kept for as long as the handlers are. */
export function createOwnStore() {
  const found = new Map<string, OwnOut>();
  const get = (kind: string, id: number) => found.get(`${kind} ${String(id)}`) ?? NOTHING;
  return {
    get,
    set(kind: string, id: number, own: OwnOut) {
      found.set(`${kind} ${String(id)}`, own);
    },
    all: () => [...found].map(([key, own]) => [key.split(' ')[0] as CurationKind, own] as const),
    /** The rows of a list with their marks, filtered as the query asks. */
    marked<Row extends { marks: MarksOut }>(
      kind: CurationKind,
      rows: readonly Row[],
      idOf: (row: Row) => number | null,
      query: URLSearchParams,
    ): Row[] {
      const tag = query.get('tag');
      return rows
        .map((row) => {
          const { favourite, hidden, note, tags } = get(kind, idOf(row) ?? 0);
          return { ...row, marks: { favourite, hidden, tags, noted: note !== '' } };
        })
        .filter(
          ({ marks }) =>
            marks.hidden === (query.get('hidden') === 'true') &&
            (query.get('favourite') !== 'true' || marks.favourite) &&
            (tag === null || marks.tags.some((one) => fold(one) === fold(tag))),
        );
    },
  };
}

function summary(store: OwnStore): SummaryOut {
  const none = (): KindCountsOut => ({ artists: 0, labels: 0, releases: 0, tracks: 0 });
  const favourites = none();
  const hidden = none();
  const tags = new Map<string, { tag: string; counts: KindCountsOut }>();
  for (const [kind, own] of store.all()) {
    favourites[PLURALS[kind]] += Number(own.favourite);
    hidden[PLURALS[kind]] += Number(own.hidden);
    for (const tag of own.tags) {
      const counted = tags.get(fold(tag)) ?? { tag, counts: none() };
      counted.counts[PLURALS[kind]] += 1;
      tags.set(fold(tag), counted);
    }
  }
  return {
    favourites,
    hidden,
    tags: [...tags.values()].sort((a, b) => a.tag.localeCompare(b.tag)),
  };
}

/** Handlers of tags, notes, favourites and hidden entries. */
export function createCurationHandlers(api: string, store: OwnStore) {
  const at = (params: Record<string, unknown>) =>
    [String(params['kind']), Number(params['id'])] as const;
  const changed = (params: Record<string, unknown>, change: (own: OwnOut) => OwnOut) => {
    const [kind, id] = at(params);
    const own = change(store.get(kind, id));
    store.set(kind, id, own);
    return HttpResponse.json(own);
  };
  return [
    http.get(`${api}/curation`, () => HttpResponse.json(summary(store))),
    http.get(`${api}/curation/:kind/:id`, ({ params }) =>
      HttpResponse.json(store.get(...at(params))),
    ),
    http.patch(`${api}/curation/:kind/:id`, async ({ params, request }) => {
      const { favourite, hidden, note } = (await request.json()) as OwnIn;
      return changed(params, (own) => ({
        ...own,
        favourite: favourite ?? own.favourite,
        hidden: hidden ?? own.hidden,
        ...(typeof note === 'string'
          ? { note, noted_at: note === '' ? null : new Date().toISOString() }
          : {}),
      }));
    }),
    http.post(`${api}/curation/:kind/:id/tags`, async ({ params, request }) => {
      const { tag } = (await request.json()) as { tag: string };
      if (fold(tag) === '') {
        return problem(422, 'invalid_tag', 'a tag needs text');
      }
      return changed(params, (own) =>
        own.tags.some((one) => fold(one) === fold(tag))
          ? own
          : { ...own, tags: [...own.tags, tag.trim()].sort((a, b) => a.localeCompare(b)) },
      );
    }),
    http.delete(`${api}/curation/:kind/:id/tags`, ({ params, request }) => {
      const tag = new URL(request.url).searchParams.get('tag') ?? '';
      return changed(params, (own) => ({
        ...own,
        tags: own.tags.filter((one) => fold(one) !== fold(tag)),
      }));
    }),
  ];
}
