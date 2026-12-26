import { useInfiniteQuery } from '@tanstack/react-query';
import type { ReactNode } from 'react';

import {
  collectionQueries,
  DiscogsNote,
  EntryLink,
  useCollectionRepository,
} from '@/entities/collection';
import { formatCount } from '@/shared/lib/time';
import { DataTable, LoadMore, Panel, QueryView } from '@/shared/ui';

import styles from './label-page.module.css';

/** Who has released on the label, the most releases first. */
export function LabelArtistsPanel({ labelId }: { readonly labelId: number }): ReactNode {
  const list = useInfiniteQuery(collectionQueries.labelArtists(useCollectionRepository(), labelId));
  return (
    <Panel title="Artists">
      <QueryView
        query={{
          data: list.data?.pages.flatMap((page) => page.items),
          error: list.error,
          refetch: list.refetch,
        }}
        loading="Loading the artists"
        failure="Could not load the artists"
      >
        {(found) =>
          found.length === 0 ? (
            <p className={styles.empty}>No artist is known on it.</p>
          ) : (
            <>
              <DataTable
                label="Artists on the label"
                rows={found}
                rowKey={({ entry }) => entry.id ?? entry.name}
                columns={[
                  {
                    id: 'name',
                    header: 'Name',
                    cell: ({ entry }) => (
                      <>
                        <EntryLink kind="artist" id={entry.id}>
                          {entry.name}
                        </EntryLink>
                        <DiscogsNote at={entry.discogs_fetched_at} />
                      </>
                    ),
                  },
                  {
                    id: 'releases',
                    header: 'Releases',
                    numeric: true,
                    cell: (row) => formatCount(row.releases),
                  },
                ]}
              />
              <LoadMore query={list} />
            </>
          )
        }
      </QueryView>
    </Panel>
  );
}
