import type { ReactNode } from 'react';

import { VisuallyHidden } from '../visually-hidden';

import styles from './completeness-mark.module.css';

const MARKS = {
  complete: { glyph: '●', label: 'complete' },
  partial: { glyph: '◐', label: 'partial' },
  none: { glyph: '○', label: 'not loaded' },
  absent: { glyph: '–', label: 'not found' },
} as const;

export type Completeness = keyof typeof MARKS;

/** The mark of a matrix cell: how much of an entry a source has given. */
export function CompletenessMark({ state }: { readonly state: Completeness }): ReactNode {
  const { glyph, label } = MARKS[state];
  return (
    <span className={styles.mark} data-state={state}>
      <span aria-hidden="true">{glyph}</span>
      <VisuallyHidden>{label}</VisuallyHidden>
    </span>
  );
}
