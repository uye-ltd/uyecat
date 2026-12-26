import { Link } from '@tanstack/react-router';
import type { ReactNode } from 'react';

import styles from './not-found-page.module.css';

/** Shown for unknown URLs. */
export function NotFoundPage(): ReactNode {
  return (
    <>
      <h1>Page not found</h1>
      <p>
        Nothing lives at this address.{' '}
        <Link to="/" className={styles.link}>
          Open the dashboard
        </Link>
      </p>
    </>
  );
}
