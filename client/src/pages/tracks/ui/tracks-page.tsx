import { useInfiniteQuery, useQuery } from '@tanstack/react-query';
import type { ReactNode } from 'react';

import { collectionQueries, TrackLink, useCollectionRepository } from '@/entities/collection';
import type { Track, TrackQuery } from '@/entities/collection';
import { OwnFilters, OwnMarks, parseOwnSearch } from '@/entities/curation';
import { overviewQueries, useOverviewRepository } from '@/entities/overview';
import { formatCount, formatLength, formatMoment } from '@/shared/lib/time';
import { DataTable, EmptyState, LoadMore, QueryView, SearchField, sourceName } from '@/shared/ui';
import type { DataTableColumn } from '@/shared/ui';

import styles from './tracks-page.module.css';

const COLUMNS: readonly DataTableColumn<Track>[] = [
  {
    id: 'title',
    header: 'Title',
    cell: (track) => (
      <>
        <TrackLink id={track.id} className={styles.title}>
          {track.title}
        </TrackLink>{' '}
        <OwnMarks marks={track.marks} />
        <span className={styles.phone}>
          {[track.artists.join(', '), track.release_title, track.year].filter(Boolean).join(' · ')}
        </span>
      </>
    ),
  },
  { id: 'artists', header: 'Artists', optional: true, cell: ({ artists }) => artists.join(', ') },
  {
    id: 'release',
    header: 'Release',
    optional: true,
    cell: ({ release_title }) => release_title ?? '–',
  },
  { id: 'year', header: 'Year', numeric: true, optional: true, cell: ({ year }) => year ?? '–' },
  {
    id: 'length',
    header: 'Length',
    numeric: true,
    cell: ({ duration_ms }) => formatLength(duration_ms),
  },
  { id: 'isrc', header: 'ISRC', optional: true, cell: ({ isrc }) => isrc ?? '–' },
  { id: 'source', header: 'Source', optional: true, cell: ({ source }) => sourceName(source) },
  {
    id: 'added',
    header: 'Added',
    numeric: true,
    optional: true,
    sorted: 'descending',
    cell: ({ added_at }) => <time dateTime={added_at}>{formatMoment(added_at)}</time>,
  },
];

/** "291,830 tracks, 50 shown"; the list gives no total of its own, so only unfiltered ones do. */
function Count({
  filtered,
  shown,
}: {
  readonly filtered: boolean;
  readonly shown: number;
}): ReactNode {
  const repository = useCollectionRepository();
  const overview = useQuery(overviewQueries.current(useOverviewRepository()));
  const size = useQuery({
    ...collectionQueries.size(repository, overview.data?.build.built_at ?? null),
    enabled: overview.data !== undefined,
  });
  const total = filtered ? undefined : size.data?.entries.tracks;
  const words = `${formatCount(shown)} shown`;
  return (
    <p className={styles.count} aria-live="polite">
      {total === undefined ? words : `${formatCount(total)} tracks, ${words}`}
    </p>
  );
}

/** Recordings, the latest added first, a page at a time. */
export function TracksPage({
  search,
  onSearchChange,
}: {
  readonly search: TrackQuery;
  readonly onSearchChange: (next: TrackQuery) => void;
}): ReactNode {
  const list = useInfiniteQuery(collectionQueries.tracks(useCollectionRepository(), search));
  const tracks = list.data?.pages.flatMap((page) => page.items);
  const filtered = Object.values(search).some((value) => value !== undefined);
  const change = (patch: { [Key in keyof TrackQuery]?: TrackQuery[Key] | undefined }) => {
    const next = Object.entries<string | true | undefined>({ ...search, ...patch }).filter(
      ([, value]) => value !== undefined,
    );
    onSearchChange(Object.fromEntries(next));
  };
  return (
    <>
      <div className={styles.header}>
        <h1>Tracks</h1>
        {tracks !== undefined && <Count filtered={filtered} shown={tracks.length} />}
      </div>
      <div className={styles.filters}>
        <SearchField
          label="Search tracks"
          value={search.q ?? ''}
          onSearch={(q) => {
            change({ q });
          }}
        />
        <OwnFilters value={parseOwnSearch({ ...search })} onChange={change} />
      </div>
      <QueryView
        query={{ data: tracks, error: list.error, refetch: list.refetch }}
        loading="Loading tracks"
        failure="Could not load tracks"
      >
        {(found) =>
          found.length === 0 ? (
            <EmptyState title={filtered ? 'No tracks match' : 'No tracks yet'}>
              {filtered
                ? 'Nothing matches this search and these filters.'
                : 'Spotify and Bandcamp tracks appear here after a job has stored them and the catalog is built.'}
            </EmptyState>
          ) : (
            <div className={styles.table}>
              <DataTable label="Tracks" columns={COLUMNS} rows={found} rowKey={(t) => t.id} />
              <LoadMore query={list} />
            </div>
          )
        }
      </QueryView>
    </>
  );
}
