import type { ReactNode } from 'react';

import styles from './centered-screen.module.css';

/** Whole window without the application frame: signing in, refusals, and failures. */
export function CenteredScreen({ children }: { readonly children: ReactNode }): ReactNode {
  return <main className={styles.screen}>{children}</main>;
}
