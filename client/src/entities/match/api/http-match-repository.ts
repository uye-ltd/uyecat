import {
  matchesDecide,
  matchesDecisions,
  matchesReview,
  matchesSide,
  matchesUndecide,
} from '@/shared/api';
import type { ApiClient } from '@/shared/api';

import type { MatchKind, MatchRepository } from '../model/match';

// The most one request gives; what was decided longer ago is found on the match review.
const LATEST = 200;
const PAGE = 25;

const filter = (kind: MatchKind | undefined, cursor: string | null) => ({
  ...(kind === undefined ? {} : { kind }),
  ...(cursor === null ? {} : { cursor }),
});

/** Match repository backed by `/api/v1/matches`. */
export function createHttpMatchRepository(client: ApiClient): MatchRepository {
  const options = { client, throwOnError: true } as const;
  return {
    latest: async () =>
      (await matchesDecisions({ ...options, query: { limit: LATEST } })).data.items,
    suggestions: async (kind, cursor) =>
      (await matchesReview({ ...options, query: { ...filter(kind, cursor), limit: PAGE } })).data,
    decisions: async (kind, cursor) =>
      (await matchesDecisions({ ...options, query: { ...filter(kind, cursor), limit: PAGE } }))
        .data,
    side: async (kind, key) => (await matchesSide({ ...options, query: { kind, key } })).data,
    decide: async (pair, decision) =>
      (await matchesDecide({ ...options, body: { ...pair, decision } })).data,
    forget: async (pair) => (await matchesUndecide({ ...options, query: pair })).data,
  };
}
