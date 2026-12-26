import type { ReactNode } from 'react';

import { Button } from '../button';

import styles from './error-state.module.css';

export interface ErrorStateProps {
  readonly title: string;
  readonly message?: string | undefined;
  readonly onRetry?: (() => void) | undefined;
}

/** Alert that explains a failure and optionally offers a retry. */
export function ErrorState({ title, message, onRetry }: ErrorStateProps): ReactNode {
  return (
    <div role="alert" className={styles.root}>
      <p className={styles.title}>{title}</p>
      {message !== undefined && <p className={styles.message}>{message}</p>}
      {onRetry !== undefined && (
        <Button variant="secondary" onClick={onRetry}>
          Try again
        </Button>
      )}
    </div>
  );
}
