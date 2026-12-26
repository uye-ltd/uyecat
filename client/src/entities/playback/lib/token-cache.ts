import { LOGIN_REJECTED, PlaybackError } from '../model/problems';
import type { PlayerToken, PlayerTokenRepository } from '../model/repository';

/** A token this close to its expiry is replaced first; the server gives ones that last longer. */
const MARGIN_MS = 60_000;

export interface TokenCache {
  /** A usable token, and never the `refused` one. */
  get(refused?: string): Promise<string>;
  clear(): void;
}

/** Keeps the token in memory, and asks for one only when it has to. */
export function createTokenCache(repository: PlayerTokenRepository): TokenCache {
  let kept: PlayerToken | null = null;
  let asking: Promise<PlayerToken> | null = null;
  return {
    get: async (refused) => {
      if (
        kept !== null &&
        kept.access_token !== refused &&
        Date.parse(kept.expires_at) - Date.now() > MARGIN_MS
      ) {
        return kept.access_token;
      }
      asking ??= repository.token().finally(() => {
        asking = null;
      });
      kept = await asking;
      if (kept.access_token === refused) {
        throw new PlaybackError(LOGIN_REJECTED, true);
      }
      return kept.access_token;
    },
    clear: () => {
      kept = null;
    },
  };
}
