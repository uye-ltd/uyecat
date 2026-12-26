import { useMutation, useQueryClient } from '@tanstack/react-query';

import { useMatchRepository } from '@/entities/match';
import type { DecisionOutcome, Pair, Verdict } from '@/entities/match';
import { overviewQueries, useOverviewRepository } from '@/entities/overview';

/**
 * Says that two records are the same or are not, or with no verdict forgets what was said. The
 * queue of suggestions is not read again: it says itself which pairs are done.
 */
export function useDecide() {
  const matches = useMatchRepository();
  const overview = useOverviewRepository();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      pair,
      verdict,
    }: {
      pair: Pair;
      verdict: Verdict | null;
    }): Promise<DecisionOutcome> =>
      verdict === null ? matches.forget(pair) : matches.decide(pair, verdict),
    onSuccess: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: ['matches', 'latest'] }),
        queryClient.invalidateQueries({ queryKey: ['matches', 'decided'] }),
        queryClient.invalidateQueries({ queryKey: overviewQueries.current(overview).queryKey }),
      ]),
  });
}
