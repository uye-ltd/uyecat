import type { DecidedOut, DecisionPair, DecisionResult } from '@/shared/api';

/** Two source records a decision is about. */
export type Pair = DecisionPair;
/** `confirm`: the same; `reject`: different. */
export type Verdict = DecidedOut['decision'];
export type Decided = DecidedOut;
/** What a decision, or forgetting one, has changed, with the state of the catalog build. */
export type DecisionOutcome = DecisionResult;

/** Port for the decisions about which records are the same. They take effect with a build. */
export interface MatchRepository {
  /** The latest decisions, the newest first. */
  latest(): Promise<Decided[]>;
  decide(pair: Pair, verdict: Verdict): Promise<DecisionOutcome>;
  forget(pair: Pair): Promise<DecisionOutcome>;
}

/** The decision about a pair, whichever way round it is written. */
export function decisionOf(decisions: readonly Decided[], pair: Pair): Decided | undefined {
  const wanted = [pair.first, pair.second].sort().join(' ');
  return decisions.find(
    ({ kind, first, second }) =>
      kind === pair.kind && [first.key, second.key].sort().join(' ') === wanted,
  );
}
