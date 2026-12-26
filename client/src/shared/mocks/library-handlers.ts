import { http, HttpResponse } from 'msw';

import {
  createFollowed,
  createLibrarySummary,
  createLibraryTracks,
  createPlaylists,
  createSavedAlbums,
} from './library-data';
import { page } from './page';
import { problem } from './problem';

const query = (request: Request) => new URL(request.url).searchParams;
const isPast = (request: Request) => query(request).get('past') === 'true';

/** A page of a list that has nothing earlier unless said so. */
function listed<Item>(request: Request, items: readonly Item[], former: readonly Item[] = []) {
  return HttpResponse.json(page(isPast(request) ? former : items, query(request)));
}

/** Handlers of `/library`. */
export function createLibraryHandlers(api: string) {
  const playlists = createPlaylists();
  return [
    http.get(`${api}/library`, () => HttpResponse.json(createLibrarySummary())),
    http.get(`${api}/library/artists`, ({ request }) =>
      listed(request, createFollowed(false), createFollowed(true)),
    ),
    http.get(`${api}/library/albums`, ({ request }) => listed(request, createSavedAlbums())),
    http.get(`${api}/library/tracks`, ({ request }) => listed(request, createLibraryTracks(false))),
    http.get(`${api}/library/playlists`, ({ request }) => listed(request, playlists)),
    http.get(`${api}/library/playlists/:id`, ({ params }) => {
      const found = playlists.find((one) => one.spotify_id === params['id']);
      return found === undefined
        ? problem(404, 'not_found', 'no such playlist')
        : HttpResponse.json(found);
    }),
    http.get(`${api}/library/playlists/:id/tracks`, ({ request, params }) =>
      HttpResponse.json(
        page(params['id'] === 'morning' ? createLibraryTracks(true) : [], query(request)),
      ),
    ),
  ];
}
