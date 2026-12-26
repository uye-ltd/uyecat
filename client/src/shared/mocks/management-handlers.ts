import { http, HttpResponse } from 'msw';

import type {
  NotificationsOut,
  ReparseOut,
  ScanSettingsChange,
  ScanSettingsValues,
  SpotifyLoginOut,
} from '@/shared/api';

import { problem } from './problem';

const DEFAULTS: ScanSettingsValues = {
  spotify_daily_ceiling: 3000,
  discogs_daily_ceiling: null,
  bandcamp_daily_ceiling: null,
  large_job_requests: 300,
  slice_requests: 200,
  stale_after_days: 30,
  catalog_max_age_hours: 24,
  notify_failures: true,
  notify_finished: true,
  notify_login: true,
  notify_long_job_minutes: 30,
};

/** An invented login, whose return address is on the page's own origin. */
export function createSpotifyLogin(changes: Partial<SpotifyLoginOut> = {}): SpotifyLoginOut {
  return {
    missing_variables: [],
    redirect_uri: `${globalThis.location.origin}/spotify/callback`,
    logged_in: true,
    display_name: 'Demo Listener',
    scopes: ['user-follow-read', 'user-library-read'],
    missing_scopes: [],
    missing_player_scopes: [],
    authorized_at: '2026-12-01T10:00:00Z',
    renewal_failed_at: null,
    ...changes,
  };
}

const QUIET: NotificationsOut = {
  configured: true,
  pending: 0,
  last_sent_at: null,
  error: null,
  error_at: null,
};

const IDLE: ReparseOut = {
  requested_at: null,
  running_since: null,
  finished_at: null,
  error: null,
  done: 0,
  total: null,
};

/** The login, the scan settings and the parser of stored responses. */
export function createManagementHandlers(api: string) {
  let login = createSpotifyLogin();
  let settings = { ...DEFAULTS };
  let reparse = IDLE;
  let notifications = QUIET;
  return [
    http.get(`${api}/notifications`, () => HttpResponse.json(notifications)),
    http.post(`${api}/notifications/test`, () => {
      // Sent at once: there is no worker to wait for.
      notifications = { ...QUIET, last_sent_at: new Date().toISOString() };
      return HttpResponse.json({ ...notifications, pending: 1 }, { status: 202 });
    }),
    http.get(`${api}/spotify/login`, () => HttpResponse.json(login)),
    http.post(`${api}/spotify/login`, () =>
      HttpResponse.json({ authorize_url: 'https://accounts.spotify.com/authorize?state=mock' }),
    ),
    http.post(`${api}/spotify/callback`, async ({ request }) => {
      const sent = (await request.json()) as { error?: string | null };
      if (sent.error !== null && sent.error !== undefined) {
        return problem(409, 'spotify_login_denied', 'You did not allow the access.');
      }
      login = createSpotifyLogin();
      return new HttpResponse(null, { status: 204 });
    }),
    http.delete(`${api}/spotify/login`, () => {
      login = createSpotifyLogin({
        logged_in: false,
        display_name: null,
        scopes: [],
        missing_scopes: ['user-follow-read', 'user-library-read'],
        missing_player_scopes: [],
        authorized_at: null,
      });
      return new HttpResponse(null, { status: 204 });
    }),
    http.get(`${api}/settings`, () => HttpResponse.json({ ...settings, defaults: DEFAULTS })),
    http.patch(`${api}/settings`, async ({ request }) => {
      const changes = (await request.json()) as ScanSettingsChange;
      const low = Object.entries(changes).find(
        ([, value]) => typeof value === 'number' && value < 0,
      );
      if (low !== undefined) {
        return problem(422, 'invalid', `${low[0]}: Input should be greater than or equal to 0`);
      }
      settings = { ...settings, ...(changes as Partial<ScanSettingsValues>) };
      return HttpResponse.json({ ...settings, defaults: DEFAULTS });
    }),
    http.get(`${api}/catalog/reparse`, () => HttpResponse.json(reparse)),
    http.post(`${api}/catalog/reparse`, () => {
      reparse = { ...IDLE, requested_at: new Date().toISOString() };
      return HttpResponse.json(reparse, { status: 202 });
    }),
  ];
}
