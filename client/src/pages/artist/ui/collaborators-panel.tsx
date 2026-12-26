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

import styles from './artist-page.module.css';

/** Who else is credited on its releases and tracks, the most shared first. */
export function CollaboratorsPanel({ artistId }: { readonly artistId: number }): ReactNode {
  const list = useInfiniteQuery(
    collectionQueries.collaborators(useCollectionRepository(), artistId),
  );
  return (
    <Panel title="Collaborators">
      <QueryView
        query={{
          data: list.data?.pages.flatMap((page) => page.items),
          error: list.error,
          refetch: list.refetch,
        }}
        loading="Loading collaborators"
        failure="Could not load collaborators"
      >
        {(found) =>
          found.length === 0 ? (
            <p className={styles.empty}>Nobody else is credited with them.</p>
          ) : (
            <>
              <DataTable
                label="Collaborators by shared work"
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
                    cell: (row) => formatCount(row.shared_releases),
                  },
                  {
                    id: 'tracks',
                    header: 'Tracks',
                    numeric: true,
                    cell: (row) => formatCount(row.shared_tracks),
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
