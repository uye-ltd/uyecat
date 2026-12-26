import { useMutation, useQueryClient } from '@tanstack/react-query';

import { matchQueries, useMatchRepository } from '@/entities/match';
import type { DecisionOutcome, Pair, Verdict } from '@/entities/match';
import { overviewQueries, useOverviewRepository } from '@/entities/overview';

/** Says that a pair is different, or takes that back to what was said before. */
export function useUnlink(pair: Pair, before: Verdict | null) {
  const matches = useMatchRepository();
  const overview = useOverviewRepository();
  const queryClient = useQueryClient();
  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: matchQueries.latest(matches).queryKey }),
      queryClient.invalidateQueries({ queryKey: overviewQueries.current(overview).queryKey }),
    ]);
  return useMutation({
    mutationFn: ({ undo }: { undo: boolean }): Promise<DecisionOutcome> => {
      if (!undo) {
        return matches.decide(pair, 'reject');
      }
      return before === null ? matches.forget(pair) : matches.decide(pair, before);
    },
    onSuccess: refresh,
  });
}
