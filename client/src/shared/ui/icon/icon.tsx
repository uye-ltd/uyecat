import type { ReactNode } from 'react';

import styles from './icon.module.css';

// Square 16px drawings with 2px strokes.
const PATHS = {
  check: 'M3 8.5 6.5 12 13 4.5',
  'chevron-down': 'M4 6l4 4 4-4',
  close: 'M4 4l8 8M12 4l-8 8',
  next: 'M4 4l6 4-6 4zM12 3v10',
  pause: 'M5.5 3v10M10.5 3v10',
  play: 'M5 3.5 12 8l-7 4.5z',
  previous: 'M12 4 6 8l6 4zM4 3v10',
} as const;

export type IconName = keyof typeof PATHS;

/** Decorative icon; the control around it carries the name. */
export function Icon({ name }: { readonly name: IconName }): ReactNode {
  return (
    <svg className={styles.icon} viewBox="0 0 16 16" aria-hidden="true">
      <path d={PATHS[name]} />
    </svg>
  );
}
