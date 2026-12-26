import { useInfiniteQuery, useQuery } from '@tanstack/react-query';
import type { ReactNode } from 'react';

import { collectionQueries, useCollectionRepository } from '@/entities/collection';
import type { ReleaseQuery } from '@/entities/collection';
import { overviewQueries, useOverviewRepository } from '@/entities/overview';
import { formatCount } from '@/shared/lib/time';
import { EmptyState } from '@/shared/ui';
import { ReleaseList } from '@/widgets/release-list';

import type { ReleaseSearch } from '../model/search';

import { Filters } from './filters';

import styles from './releases-page.module.css';

function queryOf({ saved, from, to, sort = 'name', ...rest }: ReleaseSearch): ReleaseQuery {
  return {
    ...rest,
    sort,
    ...(saved === 'saved' || saved === 'unsaved' ? { saved: saved === 'saved' } : {}),
    ...(saved === 'before' ? { savedBefore: true } : {}),
    ...(from === undefined ? {} : { yearFrom: from }),
    ...(to === undefined ? {} : { yearTo: to }),
  };
}

/** "41,906 releases, 50 shown"; the list gives no total of its own, so only unfiltered ones do. */
function Count({
  query,
  filtered,
}: {
  readonly query: ReleaseQuery;
  readonly filtered: boolean;
}): ReactNode {
  const repository = useCollectionRepository();
  const overview = useQuery(overviewQueries.current(useOverviewRepository()));
  const size = useQuery({
    ...collectionQueries.size(repository, overview.data?.build.built_at ?? null),
    enabled: overview.data !== undefined,
  });
  // The read of the list below, shared by its key.
  const list = useInfiniteQuery(collectionQueries.releases(repository, query));
  if (list.data === undefined) {
    return null;
  }
  const shown = `${formatCount(list.data.pages.flatMap((page) => page.items).length)} shown`;
  const total = filtered ? undefined : size.data?.entries.releases;
  return (
    <p className={styles.count} aria-live="polite">
      {total === undefined ? shown : `${formatCount(total)} releases, ${shown}`}
    </p>
  );
}

/** All releases, a page at a time, searched and filtered through the address. */
export function ReleasesPage({
  search,
  onSearchChange,
}: {
  readonly search: ReleaseSearch;
  readonly onSearchChange: (next: ReleaseSearch) => void;
}): ReactNode {
  const query = queryOf(search);
  const filtered = Object.entries(search).some(
    ([key, value]) => key !== 'sort' && value !== undefined,
  );
  return (
    <>
      <div className={styles.header}>
        <h1>Releases</h1>
        <Count query={query} filtered={filtered} />
      </div>
      <Filters search={search} onChange={onSearchChange} />
      <div className={styles.table}>
        <ReleaseList
          label="Releases"
          query={query}
          empty={
            filtered ? (
              <EmptyState title="No releases match">
                Nothing matches this search and these filters.
              </EmptyState>
            ) : (
              <EmptyState title="No releases yet">
                They appear here after a job has stored them and the catalog is built.
              </EmptyState>
            )
          }
        />
      </div>
    </>
  );
}
