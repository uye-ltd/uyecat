import { spotifyFinish, spotifyForget, spotifyShow, spotifyStart } from '@/shared/api';
import type { ApiClient } from '@/shared/api';

import type { SpotifyRepository } from '../model/repository';

/** Spotify repository backed by `/api/v1/spotify`. */
export function createHttpSpotifyRepository(client: ApiClient): SpotifyRepository {
  return {
    read: async () => (await spotifyShow({ client, throwOnError: true })).data,
    start: async () => (await spotifyStart({ client, throwOnError: true })).data.authorize_url,
    finish: async (body) => {
      await spotifyFinish({ client, body, throwOnError: true });
    },
    forget: async () => {
      await spotifyForget({ client, throwOnError: true });
    },
  };
}
