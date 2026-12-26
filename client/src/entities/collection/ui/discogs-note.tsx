import type { ReactNode } from 'react';

import { formatMoment } from '@/shared/lib/time';

import styles from './discogs-note.module.css';

/** How old the Discogs data behind something is; nothing when Discogs has no part in it. */
export function DiscogsNote({ at }: { readonly at: string | null }): ReactNode {
  return at === null ? null : (
    <span className={styles.note}>Discogs data of {formatMoment(at)}</span>
  );
}
