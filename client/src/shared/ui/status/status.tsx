import type { ReactNode } from 'react';

import styles from './status.module.css';

export type Tone = 'ok' | 'warning' | 'danger' | 'muted';

const GLYPHS: Readonly<Record<Tone, string>> = {
  ok: '✓',
  warning: '▲',
  danger: '✕',
  muted: '–',
};

export interface StatusProps {
  readonly tone: Tone;
  /** Says the state in words: the glyph and the color only repeat it. */
  readonly children: ReactNode;
}

/** A state in words, marked with a glyph and a color. */
export function Status({ tone, children }: StatusProps): ReactNode {
  return (
    <span className={styles.status} data-tone={tone}>
      <span className={styles.glyph} aria-hidden="true">
        {GLYPHS[tone]}
      </span>
      {children}
    </span>
  );
}
