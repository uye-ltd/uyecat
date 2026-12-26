import type { ReactNode } from 'react';

import { FinishedPanel } from './finished-panel';
import { RepeatsPanel } from './repeats-panel';
import { UnfinishedPanel } from './unfinished-panel';

import styles from './queue-page.module.css';

/** The queue of jobs, the repeats and what is over. */
export function QueuePage({ onOpenJob }: { readonly onOpenJob: (id: string) => void }): ReactNode {
  return (
    <div className={styles.page}>
      <h1>Queue</h1>
      <UnfinishedPanel />
      <RepeatsPanel />
      <FinishedPanel onOpenJob={onOpenJob} />
    </div>
  );
}
