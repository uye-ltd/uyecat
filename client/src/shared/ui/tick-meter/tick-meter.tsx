import type { ReactNode } from 'react';

import styles from './tick-meter.module.css';

const TICKS = 40;

/** A spend against a ceiling as a row of ticks. The numbers are written next to it. */
export function TickMeter({
  value,
  max,
}: {
  readonly value: number;
  readonly max: number;
}): ReactNode {
  // Any spend shows, and only a spent ceiling fills the row.
  const used =
    value >= max ? TICKS : Math.min(TICKS - 1, Math.ceil((Math.max(value, 0) / max) * TICKS));
  return (
    <span className={styles.meter} data-full={value >= max || undefined} aria-hidden="true">
      {Array.from({ length: TICKS }, (_, index) => (
        <i key={index} className={styles.tick} data-used={index < used || undefined} />
      ))}
    </span>
  );
}
