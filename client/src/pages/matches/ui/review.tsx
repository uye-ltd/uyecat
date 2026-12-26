import type { ReactNode } from 'react';

import { matchWords } from '@/entities/collection';
import type { MatchKind } from '@/entities/match';
import { getErrorMessage } from '@/shared/api';
import { formatCount } from '@/shared/lib/time';
import { Button, EmptyState, QueryView } from '@/shared/ui';

import { useKeys } from '../model/use-keys';
import { useReview } from '../model/use-review';
import type { Step } from '../model/use-review';

import { SideCard } from './side-card';

import styles from './matches-page.module.css';

const SAID = { confirm: 'Same', reject: 'Different', skip: 'Skipped' } as const;

const said = ({ suggestion: { first, second }, choice }: Step) =>
  `${SAID[choice]}: ${first.name ?? first.key} and ${second.name ?? second.key}`;

function Action({
  label,
  letter,
  disabled,
  onClick,
  variant,
}: {
  readonly label: string;
  readonly letter: string;
  readonly disabled: boolean;
  readonly onClick: () => void;
  readonly variant?: 'primary' | undefined;
}): ReactNode {
  return (
    <Button variant={variant} disabled={disabled} aria-keyshortcuts={letter} onClick={onClick}>
      {label} <kbd className={styles.key}>{letter}</kbd>
    </Button>
  );
}

/** The suggestions of one kind, or of all, one pair at a time. */
export function Review({ kind }: { readonly kind: MatchKind | undefined }): ReactNode {
  const { queue, current, last, left, skipped, saving, error, choose, undo } = useReview(kind);
  useKeys({
    s: () => {
      choose('confirm');
    },
    d: () => {
      choose('reject');
    },
    n: () => {
      choose('skip');
    },
    u: undo,
  });
  const idle = current === undefined || saving;
  return (
    <QueryView
      query={{ data: queue.data, error: queue.error, refetch: queue.refetch }}
      loading="Loading suggestions"
      failure="Could not load suggestions"
    >
      {() => (
        <div className={styles.review}>
          <p className={styles.left}>
            {formatCount(left)} left to decide
            {skipped > 0 && `, ${formatCount(skipped)} of them skipped`}
          </p>
          {current === undefined ? (
            <EmptyState title={queue.hasNextPage ? 'Loading more' : 'Nothing left to review'}>
              {skipped > 0
                ? 'Skipped pairs come back when the page is opened again.'
                : 'The next catalog build may suggest more.'}
            </EmptyState>
          ) : (
            <>
              <p className={styles.why}>
                {matchWords(current.method)} · score {current.confidence.toFixed(2)}
              </p>
              {/* Keyed by the pair, so nothing of the one before stays on screen. */}
              <div className={styles.pair} key={`${current.first.key} ${current.second.key}`}>
                <SideCard kind={current.kind} side={current.first} label="First record" />
                <SideCard kind={current.kind} side={current.second} label="Second record" />
              </div>
            </>
          )}
          <p className={styles.said} aria-live="polite">
            {last === undefined ? '' : said(last)}
          </p>
          {error !== null && (
            <p role="alert" className={styles.error}>
              {getErrorMessage(error)}
            </p>
          )}
          <div className={styles.actions} role="group" aria-label="Decision">
            <Action
              label="Same"
              letter="S"
              variant="primary"
              disabled={idle}
              onClick={() => {
                choose('confirm');
              }}
            />
            <Action
              label="Different"
              letter="D"
              disabled={idle}
              onClick={() => {
                choose('reject');
              }}
            />
            <Action
              label="Skip"
              letter="N"
              disabled={idle}
              onClick={() => {
                choose('skip');
              }}
            />
            <Action
              label="Undo"
              letter="U"
              disabled={last === undefined || saving}
              onClick={undo}
            />
          </div>
        </div>
      )}
    </QueryView>
  );
}
