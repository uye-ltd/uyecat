import { http, HttpResponse } from 'msw';

import type { SpotifyPlayerTokenOut } from '@/shared/api';

import { installFakeSpotify } from './fake-spotify';

const HOUR_MS = 3_600_000;
/** What lets the page read the answers of the stand-in, which is of another origin. */
export const CORS = {
  'Access-Control-Allow-Origin': '*',
  'Access-Control-Allow-Headers': 'Authorization, Content-Type',
  'Access-Control-Allow-Methods': 'PUT',
} as const;

/** The token of the player, and stand-ins for the SDK and the player API of Spotify. */
export function createPlaybackHandlers(api: string) {
  return [
    http.post(`${api}/spotify/player-token`, () =>
      HttpResponse.json<SpotifyPlayerTokenOut>({
        access_token: 'mock-access-token',
        expires_at: new Date(Date.now() + HOUR_MS).toISOString(),
      }),
    ),
    http.get(
      'https://sdk.scdn.co/spotify-player.js',
      () =>
        new HttpResponse(`(${installFakeSpotify.toString()})();`, {
          headers: { 'Content-Type': 'text/javascript' },
        }),
    ),
    http.options(
      'https://api.spotify.com/v1/me/player/play',
      () => new HttpResponse(null, { status: 204, headers: CORS }),
    ),
    http.put('https://api.spotify.com/v1/me/player/play', async ({ request }) => {
      window.fakeSpotify?.play((await request.json()) as object);
      return new HttpResponse(null, { status: 204, headers: CORS });
    }),
  ];
}
