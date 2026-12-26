import type { ReactNode } from 'react';

import { VisuallyHidden } from '../visually-hidden';

import styles from './spinner.module.css';

/** Loading indicator announced to assistive technology. */
export function Spinner({ label = 'Loading' }: { readonly label?: string }): ReactNode {
  return (
    <span role="status" className={styles.spinner}>
      <VisuallyHidden>{label}</VisuallyHidden>
    </span>
  );
}
