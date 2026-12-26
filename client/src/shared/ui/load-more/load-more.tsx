import type { ReactNode } from 'react';

import { getErrorMessage } from '@/shared/api';

import { Button } from '../button';

import styles from './load-more.module.css';

/** What a list needs to know of a query read page by page. */
export interface PagedQuery {
  readonly hasNextPage: boolean;
  readonly isFetchingNextPage: boolean;
  readonly isFetchNextPageError: boolean;
  readonly error: Error | null;
  readonly fetchNextPage: () => unknown;
}

/** The key under a list that reads the next page, while there is one. */
export function LoadMore({ query }: { readonly query: PagedQuery }): ReactNode {
  const { hasNextPage, isFetchingNextPage, isFetchNextPageError, error, fetchNextPage } = query;
  if (!hasNextPage) {
    return null;
  }
  return (
    <div className={styles.more}>
      {isFetchNextPageError && error !== null && <p role="alert">{getErrorMessage(error)}</p>}
      <Button
        disabled={isFetchingNextPage}
        focusableWhenDisabled
        onClick={() => {
          void fetchNextPage();
        }}
      >
        {isFetchingNextPage ? 'Loading' : 'Load more'}
      </Button>
    </div>
  );
}
