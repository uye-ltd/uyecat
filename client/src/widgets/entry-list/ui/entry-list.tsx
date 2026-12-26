import { useInfiniteQuery, useQuery } from '@tanstack/react-query';
import type { ReactNode } from 'react';

import { collectionQueries, useCollectionRepository } from '@/entities/collection';
import type { EntryKind } from '@/entities/collection';
import { overviewQueries, useOverviewRepository } from '@/entities/overview';
import { formatCount, formatMoment } from '@/shared/lib/time';
import { EmptyState, LoadMore, QueryView } from '@/shared/ui';

import type { EntrySearch } from '../model/search';

import { EntryTable } from './entry-table';
import { Filters } from './filters';

import styles from './entry-list.module.css';

const WORDS = {
  artist: { heading: 'Artists', many: 'artists' },
  label: { heading: 'Labels', many: 'labels' },
} as const;

/** Why there is nothing: the search, or a catalog that has not been built. */
function Nothing({
  kind,
  filtered,
}: {
  readonly kind: EntryKind;
  readonly filtered: boolean;
}): ReactNode {
  const build = useQuery(overviewQueries.current(useOverviewRepository())).data?.build;
  if (filtered) {
    return (
      <EmptyState title={`No ${WORDS[kind].many} match`}>
        Nothing matches this search and these filters.
      </EmptyState>
    );
  }
  if (build?.built_at === null) {
    const since = build.running_since;
    return (
      <EmptyState title="The catalog has not been built yet">
        {since === null
          ? 'It is built by itself once jobs have stored something. Start one on the dashboard.'
          : `The first build has been running since ${formatMoment(since)}.`}
      </EmptyState>
    );
  }
  return (
    <EmptyState title={`No ${WORDS[kind].many} yet`}>
      They appear here after a job has stored them and the catalog is built.
    </EmptyState>
  );
}

/** "12,412 artists, 50 shown"; the lists give no total of their own, so only unfiltered ones do. */
function Count({
  kind,
  filtered,
  shown,
}: {
  readonly kind: EntryKind;
  readonly filtered: boolean;
  readonly shown: number;
}): ReactNode {
  const repository = useCollectionRepository();
  const overview = useQuery(overviewQueries.current(useOverviewRepository()));
  const size = useQuery({
    ...collectionQueries.size(repository, overview.data?.build.built_at ?? null),
    enabled: overview.data !== undefined,
  });
  const total = filtered ? undefined : size.data?.entries[`${kind}s`];
  const words = `${formatCount(shown)} shown`;
  return (
    <p className={styles.count} aria-live="polite">
      {total === undefined ? words : `${formatCount(total)} ${WORDS[kind].many}, ${words}`}
    </p>
  );
}

/** Artists or labels, a page at a time, searched and filtered through the address. */
export function EntryList({
  kind,
  search,
  onSearchChange,
}: {
  readonly kind: EntryKind;
  readonly search: EntrySearch;
  readonly onSearchChange: (next: EntrySearch) => void;
}): ReactNode {
  const sort = search.sort ?? 'name';
  const list = useInfiniteQuery(
    collectionQueries.entries(useCollectionRepository(), kind, { ...search, sort }),
  );
  const entries = list.data?.pages.flatMap((page) => page.items);
  const filtered = [search.q, search.source, search.library, search.collected].some(
    (value) => value !== undefined,
  );
  return (
    <>
      <div className={styles.header}>
        <h1>{WORDS[kind].heading}</h1>
        {entries !== undefined && <Count kind={kind} filtered={filtered} shown={entries.length} />}
      </div>
      <Filters kind={kind} search={search} onChange={onSearchChange} />
      <QueryView
        query={{ data: entries, error: list.error, refetch: list.refetch }}
        loading={`Loading ${WORDS[kind].many}`}
        failure={`Could not load ${WORDS[kind].many}`}
      >
        {(found) =>
          found.length === 0 ? (
            <Nothing kind={kind} filtered={filtered} />
          ) : (
            <div className={styles.table}>
              <EntryTable kind={kind} sort={sort} entries={found} />
              <LoadMore query={list} />
            </div>
          )
        }
      </QueryView>
    </>
  );
}
