import { matchesDecide, matchesDecisions, matchesUndecide } from '@/shared/api';
import type { ApiClient } from '@/shared/api';

import type { MatchRepository } from '../model/match';

// The most one request gives; what was decided longer ago is found on the match review.
const LATEST = 200;

/** Match repository backed by `/api/v1/matches`. */
export function createHttpMatchRepository(client: ApiClient): MatchRepository {
  const options = { client, throwOnError: true } as const;
  return {
    latest: async () =>
      (await matchesDecisions({ ...options, query: { limit: LATEST } })).data.items,
    decide: async (pair, decision) =>
      (await matchesDecide({ ...options, body: { ...pair, decision } })).data,
    forget: async (pair) => (await matchesUndecide({ ...options, query: pair })).data,
  };
}
