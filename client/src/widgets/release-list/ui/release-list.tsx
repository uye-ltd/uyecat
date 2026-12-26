import { useInfiniteQuery } from '@tanstack/react-query';
import { Fragment } from 'react';
import type { ReactNode } from 'react';

import {
  collectionQueries,
  DiscogsNote,
  EntryLink,
  RELEASE_TYPES,
  ReleaseLink,
  useCollectionRepository,
} from '@/entities/collection';
import type { Release, ReleaseQuery, ReleaseSort } from '@/entities/collection';
import { OwnMarks } from '@/entities/curation';
import { formatMoment } from '@/shared/lib/time';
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

function columns(sort: ReleaseSort): DataTableColumn<Release>[] {
  return [
    {
      id: 'year',
      header: 'Year',
      sorted: sort === 'year' ? 'descending' : undefined,
      cell: ({ year }) => year ?? '–',
    },
    {
      id: 'title',
      header: 'Title',
      sorted: sort === 'name' ? 'ascending' : undefined,
      cell: (release) => (
        <>
          <ReleaseLink id={release.id} className={styles.title}>
            {release.title}
          </ReleaseLink>{' '}
          <OwnMarks marks={release.marks} />
          <span className={styles.phone}>
            {[
              RELEASE_TYPES[release.type],
              release.artists.map(({ name }) => name).join(', '),
              release.sources.map(sourceName).join(', '),
              ...(release.saved ? ['Saved'] : []),
            ].join(' · ')}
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
    ...(sort === 'added'
      ? [
          {
            id: 'added',
            header: 'Added',
            numeric: true,
            optional: true,
            sorted: 'descending' as const,
            cell: ({ added_at }: Release) => (
              <time dateTime={added_at}>{formatMoment(added_at)}</time>
            ),
          },
        ]
      : []),
  ];
}

/** Releases a page at a time: all of them, or those of one artist or label. */
export function ReleaseList({
  query,
  label,
  empty,
}: {
  readonly query: ReleaseQuery;
  /** Names the table. */
  readonly label: string;
  /** What is said when there is none. */
  readonly empty: ReactNode;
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
          <div className={styles.empty}>{empty}</div>
        ) : (
          <>
            <DataTable
              label={label}
              columns={columns(query.sort ?? 'year')}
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
