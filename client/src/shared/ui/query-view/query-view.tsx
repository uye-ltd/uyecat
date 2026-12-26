import type { ReactNode } from 'react';

import { getErrorMessage } from '@/shared/api';

import { ErrorState } from '../error-state';
import { Spinner } from '../spinner';
import { Status } from '../status';

import styles from './query-view.module.css';

/** What a view needs to know of a query. */
export interface ViewedQuery<Data> {
  readonly data: Data | undefined;
  readonly error: Error | null;
  readonly refetch: () => unknown;
}

/**
 * What a query gives, or that it is loading, or why it failed. What was read before stays on screen
 * when a later read fails, marked as old.
 */
export function QueryView<Data>({
  query: { data, error, refetch },
  loading,
  failure,
  children,
}: {
  readonly query: ViewedQuery<Data>;
  /** Such as "Loading the queue". */
  readonly loading: string;
  /** Such as "Could not load the queue". */
  readonly failure: string;
  readonly children: (data: Data) => ReactNode;
}): ReactNode {
  if (data === undefined) {
    return error === null ? (
      <Spinner label={loading} />
    ) : (
      <ErrorState
        title={failure}
        message={getErrorMessage(error)}
        onRetry={() => {
          void refetch();
        }}
      />
    );
  }
  return (
    <>
      {error !== null && (
        <p role="alert" className={styles.stale}>
          <Status tone="warning">Not up to date. {getErrorMessage(error)}</Status>
        </p>
      )}
      {children(data)}
    </>
  );
}
