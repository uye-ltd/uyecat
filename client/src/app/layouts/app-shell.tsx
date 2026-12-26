import { useQuery } from '@tanstack/react-query';
import { Link, useLocation } from '@tanstack/react-router';
import type { LinkProps } from '@tanstack/react-router';
import { useEffect, useRef } from 'react';
import type { ReactNode, RefObject } from 'react';

import { overviewQueries, useOverviewRepository } from '@/entities/overview';
import { APP_NAME } from '@/shared/config';
import { useTheme } from '@/shared/lib/theme';
import { formatCount } from '@/shared/lib/time';
import { Button } from '@/shared/ui';

import { SignOutButton } from './sign-out-button';

import styles from './app-shell.module.css';

interface Section {
  readonly to: LinkProps['to'];
  readonly label: string;
}

// The sections of the frame, in the groups the rules divide. A section is listed once its page
// exists: see docs/architecture.md for the ones to come.
const GROUPS: readonly (readonly Section[])[] = [
  [{ to: '/', label: 'Dashboard' }],
  [{ to: '/jobs', label: 'Queue' }],
];

/** Moves the focus to the page after a change of it, as a loaded document would start. */
function usePageFocus(): RefObject<HTMLElement | null> {
  const page = useRef<HTMLElement>(null);
  const path = useLocation({ select: (location) => location.pathname });
  const shown = useRef(path);
  useEffect(() => {
    if (shown.current !== path) {
      shown.current = path;
      page.current?.focus();
    }
  }, [path]);
  return page;
}

/** Application frame: the rail with the sections and the account, and the page beside it. */
export function AppShell({
  username,
  children,
}: {
  readonly username: string;
  readonly children: ReactNode;
}): ReactNode {
  const { theme, toggle } = useTheme();
  const page = usePageFocus();
  const jobs = useQuery(overviewQueries.current(useOverviewRepository())).data?.counts.total;
  return (
    <div className={styles.shell}>
      <a href="#content" className={styles.skip}>
        Skip to content
      </a>
      <header className={styles.rail}>
        <Link to="/" className={styles.brand}>
          {APP_NAME}
        </Link>
        <nav aria-label="Main" className={styles.nav}>
          {GROUPS.map((group) => (
            <ul key={group[0]?.label} className={styles.group}>
              {group.map(({ to, label }) => (
                <li key={to}>
                  <Link to={to} activeOptions={{ exact: to === '/' }} className={styles.section}>
                    {label}
                    {to === '/jobs' && jobs !== undefined && jobs > 0 && (
                      <span className={styles.count}>{` ${formatCount(jobs)}`}</span>
                    )}
                  </Link>
                </li>
              ))}
            </ul>
          ))}
        </nav>
        <div className={styles.account}>
          <p className={styles.user}>{username}</p>
          <Button onClick={toggle}>{theme === 'dark' ? 'Light theme' : 'Dark theme'}</Button>
          <SignOutButton />
        </div>
      </header>
      <main id="content" ref={page} tabIndex={-1} className={styles.main}>
        {children}
      </main>
    </div>
  );
}
