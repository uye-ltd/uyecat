import type { ReactNode } from 'react';

import { AppLink } from '@/shared/lib/navigation';
import { EmptyState } from '@/shared/ui';

import styles from './missing-record.module.css';

/** Said on the page of an id the catalog does not have, or not any more. */
export function MissingRecord({
  what,
}: {
  /** Such as "artist". */
  readonly what: string;
}): ReactNode {
  return (
    <>
      <h1>No such {what}</h1>
      <EmptyState
        title={`This ${what} is not in the catalog under this address`}
        action={
          <AppLink to="/search" className={styles.action}>
            Search the catalog
          </AppLink>
        }
      >
        A rebuild of the catalog can put two entries together or take one apart, and then an old
        address leads nowhere. Search for it by name.
      </EmptyState>
    </>
  );
}
