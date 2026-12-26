export { createHttpMatchRepository } from './api/http-match-repository';
export { decisionOf, MATCH_KINDS, pairId, pairOf } from './model/match';
export type {
  Decided,
  DecidedPage,
  DecisionOutcome,
  MatchKind,
  MatchRepository,
  Pair,
  SideDetail,
  Suggestion,
  SuggestionsPage,
  Verdict,
} from './model/match';
export { matchQueries } from './model/queries';
export { MatchRepositoryProvider, useMatchRepository } from './model/repository-context';
