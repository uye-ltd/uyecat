import { useQuery } from '@tanstack/react-query';
import type { ReactNode } from 'react';

import { collectionQueries, useCollectionRepository } from '@/entities/collection';
import type { CollectionSize } from '@/entities/collection';
import { overviewQueries, useOverviewRepository } from '@/entities/overview';
import { formatMoment } from '@/shared/lib/time';
import { Panel, QueryView } from '@/shared/ui';

import { DatabaseSize, Entries, Records } from './tables';

import styles from './statistics-page.module.css';

function Numbers({ size }: { readonly size: CollectionSize }): ReactNode {
  return (
    <>
      <Panel
        title="Catalog"
        aside={
          size.build.built_at === null
            ? 'not built yet'
            : `built ${formatMoment(size.build.built_at)}`
        }
      >
        <Entries size={size} />
      </Panel>
      <Panel title="Records of the sources" aside="in the catalog">
        <Records size={size} />
      </Panel>
      <Panel title="Database">
        <DatabaseSize size={size} />
      </Panel>
    </>
  );
}

/** How much is stored, of what, and how large it is. */
export function StatisticsPage(): ReactNode {
  const overview = useQuery(overviewQueries.current(useOverviewRepository()));
  const builtAt = overview.data?.build.built_at ?? null;
  const size = useQuery(collectionQueries.size(useCollectionRepository(), builtAt));
  return (
    <div className={styles.page}>
      <h1>Statistics</h1>
      <QueryView query={size} loading="Loading the statistics" failure="Could not load them">
        {(data) => <Numbers size={data} />}
      </QueryView>
    </div>
  );
}
