import type { ReactNode } from 'react';

import { sourceName } from './source-name';
import type { Source } from './source-name';

import styles from './source-badge.module.css';

/** Marks which source something comes from, by name rather than by color. */
export function SourceBadge({ source }: { readonly source: Source }): ReactNode {
  return <span className={styles.badge}>{sourceName(source)}</span>;
}
