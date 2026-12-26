import { useInfiniteQuery } from '@tanstack/react-query';
import { Fragment } from 'react';
import type { ReactNode } from 'react';

import {
  collectionQueries,
  DiscogsNote,
  EntryLink,
  RELEASE_TYPES,
  useCollectionRepository,
} from '@/entities/collection';
import type { Release, ReleaseQuery } from '@/entities/collection';
import { DataTable, LoadMore, QueryView, sourceName } from '@/shared/ui';
import type { DataTableColumn } from '@/shared/ui';

import styles from './release-list.module.css';

function Artists({ release }: { readonly release: Release }): ReactNode {
  return release.artists.map((artist, place) => (
    // Credits that name nobody share the null id.
    <Fragment key={artist.id ?? artist.name}>
      {place > 0 && ', '}
      <EntryLink kind="artist" id={artist.id}>
        {artist.name}
      </EntryLink>
    </Fragment>
  ));
}

const COLUMNS: readonly DataTableColumn<Release>[] = [
  {
    id: 'year',
    header: 'Year',
    sorted: 'descending',
    cell: ({ year }) => year ?? '–',
  },
  {
    // Releases have no page yet: a title is not a link.
    id: 'title',
    header: 'Title',
    cell: (release) => (
      <>
        <span className={styles.title}>{release.title}</span>
        <span className={styles.phone}>
          {RELEASE_TYPES[release.type]} · {release.sources.map(sourceName).join(', ')}
        </span>
        <DiscogsNote at={release.discogs_fetched_at} />
      </>
    ),
  },
  { id: 'type', header: 'Type', optional: true, cell: ({ type }) => RELEASE_TYPES[type] },
  {
    id: 'artists',
    header: 'Artists',
    optional: true,
    cell: (release) => <Artists release={release} />,
  },
  { id: 'editions', header: 'Editions', numeric: true, optional: true, cell: (r) => r.editions },
  {
    id: 'sources',
    header: 'Sources',
    optional: true,
    cell: ({ sources }) => sources.map(sourceName).join(', '),
  },
  { id: 'saved', header: 'Saved', optional: true, cell: ({ saved }) => (saved ? 'Saved' : '') },
];

/** The releases of one artist or label, the latest year first, a page at a time. */
export function ReleaseList({
  query,
  label,
  empty,
}: {
  readonly query: ReleaseQuery;
  /** Names the table. */
  readonly label: string;
  /** What is said when there is none. */
  readonly empty: string;
}): ReactNode {
  const list = useInfiniteQuery(collectionQueries.releases(useCollectionRepository(), query));
  return (
    <QueryView
      query={{
        data: list.data?.pages.flatMap((page) => page.items),
        error: list.error,
        refetch: list.refetch,
      }}
      loading="Loading releases"
      failure="Could not load releases"
    >
      {(releases) =>
        releases.length === 0 ? (
          <p className={styles.empty}>{empty}</p>
        ) : (
          <>
            <DataTable
              label={label}
              columns={COLUMNS}
              rows={releases}
              rowKey={(release) => release.id}
            />
            <LoadMore query={list} />
          </>
        )
      }
    </QueryView>
  );
}
