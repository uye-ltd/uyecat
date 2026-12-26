import type {
  CatalogKind,
  DecidedOut,
  DecisionPair,
  DecisionResult,
  MatchSideOut,
  SuggestionOut,
} from '@/shared/api';

/** Two source records a decision is about. */
export type Pair = DecisionPair;
/** `confirm`: the same; `reject`: different. */
export type Verdict = DecidedOut['decision'];
export type Decided = DecidedOut;
/** What a decision, or forgetting one, has changed, with the state of the catalog build. */
export type DecisionOutcome = DecisionResult;

export type MatchKind = CatalogKind;
export const MATCH_KINDS: readonly MatchKind[] = ['artist', 'label', 'group', 'release'];
/** A pair the build suggests may be the same. */
export type Suggestion = SuggestionOut;
/** What the catalog knows of one side of a suggestion. */
export type SideDetail = MatchSideOut;

export interface SuggestionsPage {
  readonly items: Suggestion[];
  readonly total: number;
  readonly next_cursor: string | null;
}

export interface DecidedPage {
  readonly items: Decided[];
  readonly next_cursor: string | null;
}

/** Port for the decisions about which records are the same. They take effect with a build. */
export interface MatchRepository {
  /** The latest decisions, the newest first. */
  latest(): Promise<Decided[]>;
  /** What awaits review, the surest first. */
  suggestions(kind: MatchKind | undefined, cursor: string | null): Promise<SuggestionsPage>;
  decisions(kind: MatchKind | undefined, cursor: string | null): Promise<DecidedPage>;
  side(kind: MatchKind, key: string): Promise<SideDetail>;
  decide(pair: Pair, verdict: Verdict): Promise<DecisionOutcome>;
  forget(pair: Pair): Promise<DecisionOutcome>;
}

/** One name for a pair, whichever way round it is written. */
export function pairId({ kind, first, second }: Pair): string {
  return `${kind} ${[first, second].sort().join(' ')}`;
}

export function pairOf({ kind, first, second }: Suggestion | Decided): Pair {
  return { kind, first: first.key, second: second.key };
}

/** The decision about a pair, whichever way round it is written. */
export function decisionOf(decisions: readonly Decided[], pair: Pair): Decided | undefined {
  const wanted = [pair.first, pair.second].sort().join(' ');
  return decisions.find(
    ({ kind, first, second }) =>
      kind === pair.kind && [first.key, second.key].sort().join(' ') === wanted,
  );
}
