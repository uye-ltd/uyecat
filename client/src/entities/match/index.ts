export { createHttpMatchRepository } from './api/http-match-repository';
export { decisionOf } from './model/match';
export type { Decided, DecisionOutcome, MatchRepository, Pair, Verdict } from './model/match';
export { matchQueries } from './model/queries';
export { MatchRepositoryProvider, useMatchRepository } from './model/repository-context';
