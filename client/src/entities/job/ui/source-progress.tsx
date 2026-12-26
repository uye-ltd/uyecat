import type { ReactNode } from 'react';

import { ProgressBar, sourceName, Status } from '@/shared/ui';

import { progressText, stepStatus } from '../model/words';
import type { StepLike } from '../model/words';

import styles from './source-progress.module.css';

/** How far each source of a job has come, one line each. */
export function SourceProgress({ steps }: { readonly steps: readonly StepLike[] }): ReactNode {
  return (
    <ul className={styles.list}>
      {steps.map((step) => {
        const { text, tone } = stepStatus(step);
        const name = sourceName(step.source);
        return (
          <li key={step.source} className={styles.row}>
            <span>{name}</span>
            <ProgressBar
              label={`${name} progress`}
              done={step.state === 'succeeded' ? (step.total ?? 1) : step.done}
              total={step.state === 'succeeded' ? (step.total ?? 1) : (step.total ?? 0) || 100}
              waiting={step.state === 'waiting'}
            />
            <span className={styles.number}>{progressText(step)}</span>
            <span className={styles.state}>
              <Status tone={tone}>{text}</Status>
            </span>
          </li>
        );
      })}
    </ul>
  );
}
