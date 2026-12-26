import { useInfiniteQuery, useQuery } from '@tanstack/react-query';
import type { ReactNode } from 'react';

import { matchQueries, pairId, pairOf, useMatchRepository } from '@/entities/match';
import type { Decided, MatchKind } from '@/entities/match';
import { overviewQueries, useOverviewRepository } from '@/entities/overview';
import { useDecide } from '@/features/decide-match';
import { getErrorMessage } from '@/shared/api';
import { formatMoment } from '@/shared/lib/time';
import { Button, LoadMore, Panel, QueryView } from '@/shared/ui';

import { sourceOf } from '../model/source';

import type { Side } from './side-card';

import styles from './matches-page.module.css';

function Record({ side }: { readonly side: Side }): ReactNode {
  const name = side.name ?? side.key;
  return (
    <span>
      {side.url === null ? (
        name
      ) : (
        <a href={side.url} target="_blank" rel="noreferrer">
          {name}
        </a>
      )}{' '}
      <span className={styles.note}>{sourceOf(side.key)}</span>
    </span>
  );
}

function Row({
  decided,
  pending,
  onUndo,
}: {
  readonly decided: Decided;
  readonly pending: boolean;
  readonly onUndo: () => void;
}): ReactNode {
  const { first, second, decision, decided_at, applied } = decided;
  return (
    <li className={styles.row}>
      <div className={styles.text}>
        <p className={styles.records}>
          <b>{decision === 'confirm' ? 'Same' : 'Different'}</b>
          <Record side={first} />
          <Record side={second} />
        </p>
        <p className={styles.note}>
          {formatMoment(decided_at)} · {applied ? 'applied' : 'waits for the next build'}
        </p>
      </div>
      <Button
        size="sm"
        disabled={pending}
        aria-label={`Undo the decision about ${first.name ?? first.key} and ${second.name ?? second.key}`}
        onClick={onUndo}
      >
        Undo
      </Button>
    </li>
  );
}

/** What has been decided, the latest first, each with the way back. */
export function DecidedPanel({ kind }: { readonly kind: MatchKind | undefined }): ReactNode {
  const overview = useQuery(overviewQueries.current(useOverviewRepository()));
  const list = useInfiniteQuery(
    matchQueries.decided(useMatchRepository(), kind, overview.data?.build.built_at ?? null),
  );
  const forget = useDecide();
  return (
    <Panel title="Decided">
      <QueryView
        query={{
          data: list.data?.pages.flatMap((page) => page.items),
          error: list.error,
          refetch: list.refetch,
        }}
        loading="Loading decisions"
        failure="Could not load decisions"
      >
        {(found) =>
          found.length === 0 ? (
            <p className={styles.empty}>No decisions yet.</p>
          ) : (
            <>
              <ul className={styles.decided}>
                {found.map((decided) => (
                  <Row
                    key={pairId(pairOf(decided))}
                    decided={decided}
                    pending={forget.isPending}
                    onUndo={() => {
                      forget.mutate({ pair: pairOf(decided), verdict: null });
                    }}
                  />
                ))}
              </ul>
              <LoadMore query={list} />
            </>
          )
        }
      </QueryView>
      {forget.isError && (
        <p role="alert" className={styles.error}>
          {getErrorMessage(forget.error)}
        </p>
      )}
    </Panel>
  );
}
