import type { ReactNode } from 'react';

import { MATCH_KINDS } from '@/entities/match';
import type { MatchKind } from '@/entities/match';
import { BuildState } from '@/features/request-build';
import { Button } from '@/shared/ui';

import { DecidedPanel } from './decided-panel';
import { Review } from './review';

import styles from './matches-page.module.css';

const WORDS: Readonly<Record<MatchKind, string>> = {
  artist: 'Artists',
  label: 'Labels',
  group: 'Releases',
  release: 'Editions',
};

/** Keys rather than a list, so the letters of the decisions stay at work after choosing. */
function Kinds({
  kind,
  onKindChange,
}: {
  readonly kind: MatchKind | undefined;
  readonly onKindChange: (kind: MatchKind | undefined) => void;
}): ReactNode {
  return (
    <div className={styles.kinds} role="group" aria-label="Kind">
      {[undefined, ...MATCH_KINDS].map((one) => (
        <Button
          key={one ?? 'all'}
          aria-pressed={one === kind}
          onClick={() => {
            onKindChange(one);
          }}
        >
          {one === undefined ? 'All' : WORDS[one]}
        </Button>
      ))}
    </div>
  );
}

/** Which records of the sources are the same: the suggestions and the decisions made. */
export function MatchesPage({
  kind,
  onKindChange,
}: {
  readonly kind: MatchKind | undefined;
  readonly onKindChange: (kind: MatchKind | undefined) => void;
}): ReactNode {
  return (
    <div className={styles.page}>
      <h1>Matches</h1>
      <div className={styles.about}>
        <p className={styles.note}>A decision takes effect with the next catalog build.</p>
        <BuildState />
      </div>
      <Kinds kind={kind} onKindChange={onKindChange} />
      <Review kind={kind} />
      <DecidedPanel kind={kind} />
    </div>
  );
}
