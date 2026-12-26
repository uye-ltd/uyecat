import { useQuery } from '@tanstack/react-query';
import { Link, useLocation, useNavigate } from '@tanstack/react-router';
import type { LinkProps } from '@tanstack/react-router';
import { useEffect, useRef, useState } from 'react';
import type { ReactNode, RefObject } from 'react';

import { collectionQueries, useCollectionRepository } from '@/entities/collection';
import { overviewQueries, useOverviewRepository } from '@/entities/overview';
import { APP_NAME } from '@/shared/config';
import { useTheme } from '@/shared/lib/theme';
import { formatCompact, formatCount } from '@/shared/lib/time';
import { Button, Dialog } from '@/shared/ui';
import { PlayerBar } from '@/widgets/player-bar';

import { SignOutButton } from './sign-out-button';

import styles from './app-shell.module.css';

interface Section {
  readonly to: LinkProps['to'];
  readonly label: string;
}

// The sections of the frame, in the groups the rules divide. A section is listed once its page
// exists: see docs/architecture.md for the ones to come.
const GROUPS: readonly (readonly Section[])[] = [
  [
    { to: '/', label: 'Dashboard' },
    { to: '/search', label: 'Search' },
    { to: '/artists', label: 'Artists' },
    { to: '/labels', label: 'Labels' },
    { to: '/releases', label: 'Releases' },
    { to: '/tracks', label: 'Tracks' },
    { to: '/library', label: 'My library' },
  ],
  [
    { to: '/jobs', label: 'Queue' },
    { to: '/matches', label: 'Matches' },
    { to: '/marked', label: 'Tags and favourites' },
    { to: '/statistics', label: 'Statistics' },
    { to: '/settings', label: 'Settings' },
  ],
];

// A phone has room for one row of keys: these, and the rest behind "More".
const ON_PHONE: ReadonlySet<Section['to']> = new Set(['/', '/search', '/library', '/jobs']);

const isTyping = (target: EventTarget | null) =>
  target instanceof HTMLElement &&
  (target.isContentEditable || target.matches('input, textarea, select, [role="combobox"]'));

/** Which search a key asks for: the one of the page, the search page, or none. */
function searchKeyOf(event: KeyboardEvent): 'here' | 'page' | null {
  const modified = event.ctrlKey || event.metaKey;
  if (modified) {
    return event.key.toLowerCase() === 'k' ? 'page' : null;
  }
  return event.key === '/' && !isTyping(event.target) ? 'here' : null;
}

/** "/" leads to the search field of the page or to the search page; Ctrl or Cmd+K to the latter. */
function useSearchKeys(): void {
  const navigate = useNavigate();
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const asked = searchKeyOf(event);
      if (asked === null) {
        return;
      }
      event.preventDefault();
      const field = document.querySelector<HTMLInputElement>('main input[type="search"]');
      if (asked === 'here' && field !== null) {
        field.focus();
      } else {
        void navigate({ to: '/search' });
      }
    };
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('keydown', onKey);
    };
  }, [navigate]);
}

/** The numbers shown beside the sections that list things. */
function useCounts(): Partial<Record<string, string>> {
  const jobs = useQuery(overviewQueries.current(useOverviewRepository())).data;
  const builtAt = jobs?.build.built_at ?? null;
  const size = useQuery(collectionQueries.size(useCollectionRepository(), builtAt)).data;
  const total = jobs?.counts.total ?? 0;
  return {
    ...(total > 0 ? { '/jobs': formatCount(total) } : {}),
    ...(size
      ? {
          '/artists': formatCompact(size.entries.artists),
          '/labels': formatCompact(size.entries.labels),
          '/releases': formatCompact(size.entries.releases),
          '/tracks': formatCompact(size.entries.tracks),
        }
      : {}),
  };
}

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

/** The sections that have no key of their own on a phone, in a sheet over the page. */
function More({ counts }: { readonly counts: Partial<Record<string, string>> }): ReactNode {
  const [open, setOpen] = useState(false);
  const path = useLocation({ select: (location) => location.pathname });
  const rest = GROUPS.flat().filter(({ to }) => !ON_PHONE.has(to));
  const here = rest.some(({ to = '/' }) => path === to || path.startsWith(`${to}/`));
  return (
    <div className={styles.more}>
      <button
        type="button"
        className={styles.moreKey}
        aria-haspopup="dialog"
        data-current={here || undefined}
        onClick={() => {
          setOpen(true);
        }}
      >
        More
      </button>
      <Dialog open={open} onOpenChange={setOpen} title="More sections" sheet>
        <nav aria-label="More sections">
          <ul className={styles.sheet}>
            {rest.map(({ to = '/', label }) => (
              <li key={to}>
                <Link
                  to={to}
                  className={styles.entry}
                  onClick={() => {
                    setOpen(false);
                  }}
                >
                  {label}
                  {counts[to] !== undefined && (
                    <span className={styles.count}>{` ${counts[to]}`}</span>
                  )}
                </Link>
              </li>
            ))}
          </ul>
        </nav>
      </Dialog>
    </div>
  );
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
  const counts = useCounts();
  useSearchKeys();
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
              {group.map(({ to = '/', label }) => (
                <li key={to} data-phone={ON_PHONE.has(to) || undefined}>
                  <Link to={to} activeOptions={{ exact: to === '/' }} className={styles.section}>
                    {label}
                    {counts[to] !== undefined && (
                      <span className={styles.count}>{` ${counts[to]}`}</span>
                    )}
                  </Link>
                </li>
              ))}
            </ul>
          ))}
          <More counts={counts} />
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
      <PlayerBar />
    </div>
  );
}
