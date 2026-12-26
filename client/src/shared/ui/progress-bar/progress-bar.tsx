import { Progress } from '@base-ui/react/progress';
import type { ReactNode } from 'react';

import styles from './progress-bar.module.css';

export interface ProgressBarProps {
  /** Accessible name, such as "Spotify progress". */
  readonly label: string;
  readonly done: number;
  /** Null while the total is not known. */
  readonly total: number | null;
  /** Hatched: it stands still until a source answers again. */
  readonly waiting?: boolean | undefined;
}

/** How far a step has come. The numbers are written next to it by the caller. */
export function ProgressBar({ label, done, total, waiting = false }: ProgressBarProps): ReactNode {
  return (
    <Progress.Root
      aria-label={label}
      value={total === null ? null : Math.min(done, total)}
      max={total ?? 100}
      className={styles.root}
      data-waiting={waiting || undefined}
    >
      <Progress.Track className={styles.track}>
        <Progress.Indicator className={styles.indicator} />
      </Progress.Track>
    </Progress.Root>
  );
}
