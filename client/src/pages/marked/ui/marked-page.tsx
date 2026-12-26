import { useQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import type { ReactNode } from 'react';

import { ownQueries, useCurationRepository } from '@/entities/curation';
import type { OwnSummary } from '@/entities/curation';
import { formatCount } from '@/shared/lib/time';
import { Panel, QueryView } from '@/shared/ui';

import styles from './marked-page.module.css';

type Counts = OwnSummary['favourites'];
type Filter = { tag: string } | { favourite: true } | { hidden: true };

const LISTS = [
  { to: '/artists', key: 'artists', one: 'artist' },
  { to: '/labels', key: 'labels', one: 'label' },
  { to: '/releases', key: 'releases', one: 'release' },
  { to: '/tracks', key: 'tracks', one: 'track' },
] as const;

/** Links to the lists that have something, each filtered to it. */
function Lists({
  counts,
  filter,
  of,
}: {
  readonly counts: Counts;
  readonly filter: Filter;
  /** Completes the name of a link: "3 artists tagged dub". */
  readonly of: string;
}): ReactNode {
  const found = LISTS.filter(({ key }) => counts[key] > 0);
  if (found.length === 0) {
    return <span className={styles.note}>None</span>;
  }
  return (
    <span className={styles.lists}>
      {found.map(({ to, key, one }) => (
        <Link
          key={key}
          to={to}
          search={filter}
          aria-label={`${formatCount(counts[key])} ${counts[key] === 1 ? one : key} ${of}`}
        >
          {formatCount(counts[key])} {counts[key] === 1 ? one : key}
        </Link>
      ))}
    </span>
  );
}

function Summary({ summary }: { readonly summary: OwnSummary }): ReactNode {
  return (
    <div className={styles.page}>
      <Panel title="Favourites">
        <p className={styles.body}>
          <Lists counts={summary.favourites} filter={{ favourite: true }} of="marked favourite" />
        </p>
      </Panel>
      <Panel title="Tags">
        {summary.tags.length === 0 ? (
          <p className={styles.body}>
            No tags yet. Add one on the page of an artist, label, release or track.
          </p>
        ) : (
          <ul className={styles.tags}>
            {summary.tags.map(({ tag, counts }) => (
              <li key={tag} className={styles.tag}>
                <b>{tag}</b>
                <Lists counts={counts} filter={{ tag }} of={`tagged ${tag}`} />
              </li>
            ))}
          </ul>
        )}
      </Panel>
      <Panel title="Hidden">
        <p className={styles.body}>
          <Lists counts={summary.hidden} filter={{ hidden: true }} of="hidden" />
        </p>
      </Panel>
    </div>
  );
}

/** Everything the user has marked: favourites, tags and what is hidden. */
export function MarkedPage(): ReactNode {
  const summary = useQuery(ownQueries.summary(useCurationRepository()));
  return (
    <>
      <h1>Tags and favourites</h1>
      <QueryView query={summary} loading="Loading your marks" failure="Could not load your marks">
        {(found) => <Summary summary={found} />}
      </QueryView>
    </>
  );
}
