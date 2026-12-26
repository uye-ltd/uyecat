import { useId } from 'react';
import type { ReactNode } from 'react';

import styles from './panel.module.css';

export interface PanelProps {
  /** Heading of the panel, which also names its region. */
  readonly title: string;
  /** A count or a remark at the end of the heading. */
  readonly aside?: ReactNode;
  readonly children: ReactNode;
}

/** A box with a heading: every block of the interface. It has no padding of its own. */
export function Panel({ title, aside, children }: PanelProps): ReactNode {
  const id = useId();
  return (
    <section className={styles.panel} aria-labelledby={id}>
      <div className={styles.header}>
        <h2 id={id}>{title}</h2>
        {aside !== undefined && <p className={styles.aside}>{aside}</p>}
      </div>
      {children}
    </section>
  );
}
