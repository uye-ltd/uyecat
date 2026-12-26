import { http, HttpResponse } from 'msw';

import type { Me } from '@/shared/api';

import { createCatalogHandlers } from './catalog-handlers';
import { createStatistics } from './collection-data';
import { createCurationHandlers, createOwnStore } from './curation-handlers';
import { createJobHandlers, createJobStore } from './jobs-handlers';
import { createLibraryHandlers } from './library-handlers';
import { createManagementHandlers } from './management-handlers';
import { createOverview } from './overview-data';
import { createPlaybackHandlers } from './playback-handlers';
import { problem } from './problem';
import { createRecordHandlers } from './records-handlers';

const EDITOR: Me = { username: 'demo', roles: ['editor'] };

/** Handlers implementing `openapi/openapi.json` for an editor who is signed in until `/auth/logout`. */
export function createHandlers(baseUrl = '') {
  let signedIn = true;
  const store = createJobStore();
  const own = createOwnStore();
  // A build that was asked for is seen on the overview.
  const catalog: { requestedAt: string | null } = { requestedAt: null };
  const overview = () => {
    const now = createOverview(store.jobs);
    return catalog.requestedAt === null
      ? now
      : { ...now, build: { ...now.build, requested_at: catalog.requestedAt } };
  };
  const api = `${baseUrl}/api/v1`;
  return [
    // Without a session every endpoint refuses; with one, the handlers below answer.
    http.all(`${api}/*`, () =>
      signedIn ? undefined : problem(401, 'login_required', 'log in to continue'),
    ),
    http.get(`${api}/me`, () => HttpResponse.json(EDITOR)),
    http.post(`${baseUrl}/auth/logout`, () => {
      signedIn = false;
      return new HttpResponse(null, { status: 204 });
    }),
    http.get(`${api}/overview`, () => HttpResponse.json(overview())),
    http.get(`${api}/statistics`, () => HttpResponse.json(createStatistics())),
    ...createCatalogHandlers(api, own),
    ...createRecordHandlers(api, own, catalog),
    ...createCurationHandlers(api, own),
    ...createLibraryHandlers(api),
    ...createJobHandlers(api, store),
    ...createManagementHandlers(api),
    ...createPlaybackHandlers(api),
  ];
}
