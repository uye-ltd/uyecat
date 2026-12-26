import { useQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import type { ReactNode } from 'react';

import { collectionQueries, useCollectionRepository } from '@/entities/collection';
import type { CatalogBuild } from '@/entities/overview';
import { formatBytes, formatCount, formatMoment } from '@/shared/lib/time';
import { Panel, QueryView, Status } from '@/shared/ui';
import type { Tone } from '@/shared/ui';

import styles from './collection-panel.module.css';

function state(build: CatalogBuild): { tone: Tone; text: string } {
  if (build.running_since !== null) {
    return { tone: 'ok', text: `Building since ${formatMoment(build.running_since)}` };
  }
  if (build.error !== null) {
    return { tone: 'danger', text: 'The last build failed' };
  }
  if (build.requested_at !== null) {
    return { tone: 'warning', text: 'A build is requested' };
  }
  if (build.due) {
    return { tone: 'warning', text: 'Behind the stored data' };
  }
  return build.built_at === null
    ? { tone: 'muted', text: 'Nothing to build yet' }
    : { tone: 'ok', text: 'Up to date' };
}

function Build({ build }: { readonly build: CatalogBuild }): ReactNode {
  const { tone, text } = state(build);
  return (
    <>
      <dt>Catalog built</dt>
      <dd>{build.built_at === null ? 'never' : formatMoment(build.built_at)}</dd>
      <dt>Catalog state</dt>
      <dd>
        <Status tone={tone}>{text}</Status>
      </dd>
      {build.next_at !== null && build.due && build.running_since === null && (
        <>
          <dt>Next build</dt>
          <dd>not before {formatMoment(build.next_at)}</dd>
        </>
      )}
      {build.error !== null && (
        <>
          <dt>Error</dt>
          <dd>{build.error}</dd>
        </>
      )}
    </>
  );
}

const ENTRIES = [
  ['artists', 'Artists'],
  ['labels', 'Labels'],
  ['releases', 'Releases'],
  ['tracks', 'Tracks'],
] as const;

/** The number of one kind, leading to its list where there is one. */
function Count({ of, value }: { readonly of: string; readonly value: number }): ReactNode {
  const words = formatCount(value);
  if (of !== 'artists' && of !== 'labels') {
    return words;
  }
  return (
    <Link to={`/${of}`} aria-label={`${words} ${of}`}>
      {words}
    </Link>
  );
}

/** How much is collected, and whether the catalog is behind what the scans stored. */
export function CollectionPanel({ build }: { readonly build: CatalogBuild }): ReactNode {
  const size = useQuery(collectionQueries.size(useCollectionRepository(), build.built_at));
  return (
    <Panel title="Collection">
      <QueryView query={size} loading="Loading the size" failure="Could not load the size">
        {({ entries, database_bytes }) => (
          <dl className={styles.list}>
            {ENTRIES.map(([key, label]) => (
              <div key={key} className={styles.pair}>
                <dt>{label}</dt>
                <dd>
                  <Count of={key} value={entries[key]} />
                </dd>
              </div>
            ))}
            <dt>Database</dt>
            <dd>{formatBytes(database_bytes)}</dd>
          </dl>
        )}
      </QueryView>
      <dl className={styles.list}>
        <Build build={build} />
      </dl>
    </Panel>
  );
}
