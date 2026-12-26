import { spotifyPlayerToken } from '@/shared/api';
import type { ApiClient } from '@/shared/api';

import type { PlayerTokenRepository } from '../model/repository';

/** Player tokens of `/api/v1/spotify/player-token`. */
export function createHttpPlayerTokenRepository(client: ApiClient): PlayerTokenRepository {
  return {
    token: async () => (await spotifyPlayerToken({ client, throwOnError: true })).data,
  };
}
