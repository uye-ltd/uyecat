import { http, HttpResponse } from 'msw';

import type { EntryOut, SearchOut } from '@/shared/api';

import {
  createArtistDetail,
  createArtists,
  createCatalogReleases,
  createCollaborators,
  createLabelArtists,
  createLabelDetail,
  createLabels,
} from './catalog-data';
import { createReleases } from './collection-data';
import type { OwnStore } from './curation-handlers';
import { page } from './page';
import { problem } from './problem';
import { createAllReleases } from './records-data';
import { listReleases } from './records-handlers';

const ORDERS: Readonly<Record<string, (a: EntryOut, b: EntryOut) => number>> = {
  name: (a, b) => a.entry.name.localeCompare(b.entry.name),
  releases: (a, b) => b.releases - a.releases,
  added: (a, b) => b.added_at.localeCompare(a.added_at),
};

const named = (q: string, name: string) => name.toLowerCase().includes(q.toLowerCase());

const inLibrary = ({ library }: EntryOut, asked: string) =>
  ({
    followed: library.followed,
    saved: library.saved_albums + library.saved_tracks > 0,
    former:
      library.followed_before || library.saved_albums_before + library.saved_tracks_before > 0,
  })[asked] ?? false;

function entries(
  kind: 'artist' | 'label',
  all: readonly EntryOut[],
  request: Request,
  own: OwnStore,
) {
  const query = new URL(request.url).searchParams;
  const wanted: [string, (one: EntryOut, value: string) => boolean][] = [
    ['q', (one, value) => named(value, one.entry.name)],
    ['source', (one, value) => one.entry.sources.includes(value as 'spotify')],
    ['library', inLibrary],
    ['collected', (one, value) => one.collected === value],
  ];
  const found = wanted.reduce(
    (left, [name, matches]) => {
      const value = query.get(name);
      return value === null ? left : left.filter((one) => matches(one, value));
    },
    own.marked(kind, all, (one) => one.entry.id, query),
  );
  return HttpResponse.json(page(found.sort(ORDERS[query.get('sort') ?? 'name']), query));
}

const missing = () => problem(404, 'not_found', 'not in the catalog');

/** Handlers of artists, labels, releases and search over one invented catalog. */
export function createCatalogHandlers(api: string, own: OwnStore) {
  const artists = createArtists();
  const labels = createLabels();
  const byId = (all: readonly EntryOut[], id: unknown) =>
    all.find((one) => one.entry.id === Number(id));
  return [
    http.get(`${api}/artists`, ({ request }) => entries('artist', artists, request, own)),
    http.get(`${api}/labels`, ({ request }) => entries('label', labels, request, own)),
    http.get(`${api}/artists/:id`, ({ params }) => {
      const found = byId(artists, params['id']);
      return found === undefined ? missing() : HttpResponse.json(createArtistDetail(found));
    }),
    http.get(`${api}/labels/:id`, ({ params }) => {
      const found = byId(labels, params['id']);
      return found === undefined ? missing() : HttpResponse.json(createLabelDetail(found));
    }),
    http.get(`${api}/artists/:id/collaborators`, () => HttpResponse.json(createCollaborators())),
    http.get(`${api}/labels/:id/artists`, () => HttpResponse.json(createLabelArtists())),
    http.get(`${api}/releases`, ({ request }) => {
      const query = new URL(request.url).searchParams;
      const role = query.get('role') === 'appearance' ? 'appearance' : 'main';
      const type = query.get('type');
      if (query.get('artist_id') === null && query.get('label_id') === null) {
        // The dashboard asks for the few added last; the list of releases asks for a page.
        return HttpResponse.json(
          query.get('limit') === '5'
            ? { items: createReleases(), next_cursor: null }
            : listReleases(
                own.marked('group', createAllReleases(), (one) => one.id, query),
                query,
              ),
        );
      }
      const found = own
        .marked('group', createCatalogReleases(role), (one) => one.id, query)
        .filter((release) => type === null || release.type === type);
      return HttpResponse.json(page(found, query));
    }),
    http.get(`${api}/search`, ({ request }) => {
      const q = new URL(request.url).searchParams.get('q') ?? '';
      const matching = (all: readonly EntryOut[]) =>
        all
          .filter((one) => named(q, one.entry.name))
          .slice(0, 8)
          .map((one) => one.entry);
      const results: SearchOut = {
        artists: matching(artists),
        labels: matching(labels),
        releases: createCatalogReleases('main').filter((release) => named(q, release.title)),
        tracks: [],
      };
      return HttpResponse.json(results);
    }),
    // A key `source:old` stands for a record whose entry a rebuild has moved.
    http.get(`${api}/records/entry`, ({ request }) => {
      const query = new URL(request.url).searchParams;
      const kind = query.get('kind');
      return query.get('key')?.endsWith(':old') === true
        ? HttpResponse.json({ id: kind === 'group' ? 101 : 1, kind })
        : missing();
    }),
  ];
}
