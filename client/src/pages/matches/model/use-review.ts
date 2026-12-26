import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';

import { matchQueries, pairId, pairOf, useMatchRepository } from '@/entities/match';
import type { MatchKind, Pair, Suggestion, Verdict } from '@/entities/match';
import { overviewQueries, useOverviewRepository } from '@/entities/overview';
import { useDecide } from '@/features/decide-match';

/** What has been done with a pair of the queue. */
export type Done = 'decided' | 'skipped';
export type Choice = Verdict | 'skip';

export interface Step {
  readonly suggestion: Suggestion;
  readonly choice: Choice;
}

// The next page is asked for before the pairs at hand run out.
const AHEAD = 5;

/** Reads the sides of a pair before it is shown. */
function useAhead(next: Suggestion | undefined): void {
  const repository = useMatchRepository();
  const client = useQueryClient();
  const kind = next?.kind;
  const first = next?.first.key;
  const second = next?.second.key;
  useEffect(() => {
    if (kind !== undefined && first !== undefined && second !== undefined) {
      for (const key of [first, second]) {
        // A failure shows when the pair is, so none is told here.
        client.query(matchQueries.side(repository, kind, key)).catch(() => undefined);
      }
    }
  }, [client, repository, kind, first, second]);
}

/**
 * The review of the suggestions, one pair at a time: which pair is shown, what was done with those
 * before it, and the way back.
 */
export function useReview(kind: MatchKind | undefined) {
  const repository = useMatchRepository();
  const overview = useQuery(overviewQueries.current(useOverviewRepository()));
  const builtAt = overview.data?.build.built_at ?? null;
  const queue = useInfiniteQuery({
    ...matchQueries.review(repository, kind, builtAt),
    // A build changes the queue, so the time of the last one is part of its key.
    enabled: !overview.isPending,
  });
  const decide = useDecide();
  const [done, setDone] = useState<ReadonlyMap<string, Done>>(() => new Map());
  const [history, setHistory] = useState<readonly Step[]>([]);
  // Keys come faster than the screen is redrawn; only one answer is awaited at a time.
  const busy = useRef(false);

  const items = queue.data?.pages.flatMap((page) => page.items) ?? [];
  const open = items.filter((one) => !done.has(pairId(pairOf(one))));
  const [current, next] = open;
  const decided = items.filter((one) => done.get(pairId(pairOf(one))) === 'decided').length;
  const total = queue.data?.pages[0]?.total ?? 0;
  useAhead(next);

  const { hasNextPage, isFetchingNextPage, isError, fetchNextPage } = queue;
  useEffect(() => {
    if (open.length < AHEAD && hasNextPage && !isFetchingNextPage && !isError) {
      void fetchNextPage();
    }
  }, [open.length, hasNextPage, isFetchingNextPage, isError, fetchNextPage]);

  const mark = (pair: Pair, state: Done | null): void => {
    setDone((before) => {
      const after = new Map(before);
      if (state === null) {
        after.delete(pairId(pair));
      } else {
        after.set(pairId(pair), state);
      }
      return after;
    });
  };

  const choose = (choice: Choice): void => {
    if (current === undefined || busy.current) {
      return;
    }
    const pair = pairOf(current);
    const step = { suggestion: current, choice };
    const finish = (state: Done) => {
      mark(pair, state);
      setHistory((before) => [...before, step]);
    };
    if (choice === 'skip') {
      finish('skipped');
      return;
    }
    busy.current = true;
    decide.mutate(
      { pair, verdict: choice },
      {
        onSuccess: () => {
          finish('decided');
        },
        onSettled: () => {
          busy.current = false;
        },
      },
    );
  };

  /** Takes a pair back into the queue, forgetting what was decided about it. */
  const takeBack = (pair: Pair, decided: boolean): void => {
    if (busy.current) {
      return;
    }
    const drop = () => {
      mark(pair, null);
      setHistory((before) =>
        before.filter(({ suggestion }) => pairId(pairOf(suggestion)) !== pairId(pair)),
      );
    };
    if (!decided) {
      drop();
      return;
    }
    busy.current = true;
    decide.mutate(
      { pair, verdict: null },
      {
        onSuccess: drop,
        onSettled: () => {
          busy.current = false;
        },
      },
    );
  };

  const last = history.at(-1);
  return {
    queue,
    current,
    last,
    left: Math.max(total - decided, 0),
    skipped: items.filter((one) => done.get(pairId(pairOf(one))) === 'skipped').length,
    saving: decide.isPending,
    error: decide.error,
    choose,
    takeBack,
    undo: (): void => {
      if (last !== undefined) {
        takeBack(pairOf(last.suggestion), last.choice !== 'skip');
      }
    },
  };
}
