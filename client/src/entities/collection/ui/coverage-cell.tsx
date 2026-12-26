import type { ReactNode } from 'react';

import { formatCount } from '@/shared/lib/time';
import { CompletenessMark } from '@/shared/ui';
import type { Completeness } from '@/shared/ui';

import type { Coverage } from '../model/collection';

import styles from './coverage-cell.module.css';

const MARKS: Readonly<Record<Coverage['state'], Completeness | null>> = {
  complete: 'complete',
  partial: 'partial',
  not_collected: 'none',
  unlinked: 'absent',
  unknown: null,
};

/** "49 of 49" where the source has a listing, else what is stored. */
function counted({ state, stored, listed, missing, known }: Coverage): string {
  if (state === 'unlinked') {
    return 'not linked';
  }
  // Releases that other jobs brought, of an entry whose own have not been collected.
  if (listed === null && stored === 0 && known > 0) {
    return `${formatCount(known)} known`;
  }
  return listed === null
    ? formatCount(stored)
    : `${formatCount(listed - (missing ?? 0))} of ${formatCount(listed)}`;
}

/** A cell of the matrix: how much of an artist or label one source has given. */
export function CoverageCell({ coverage }: { readonly coverage: Coverage }): ReactNode {
  const mark = MARKS[coverage.state];
  return (
    <span className={styles.cell} data-state={coverage.state}>
      <span>{counted(coverage)}</span>
      {mark !== null && <CompletenessMark state={mark} />}
    </span>
  );
}
