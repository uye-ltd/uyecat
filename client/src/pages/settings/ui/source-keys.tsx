import { useQuery } from '@tanstack/react-query';
import type { ReactNode } from 'react';

import { overviewQueries, useOverviewRepository } from '@/entities/overview';
import { QueryView, sourceName, Status } from '@/shared/ui';

import styles from './settings-page.module.css';

/** Whether each source has its keys; their values never leave the server. */
export function SourceKeys(): ReactNode {
  const overview = useQuery(overviewQueries.current(useOverviewRepository()));
  return (
    <QueryView query={overview} loading="Loading the sources" failure="Could not load them">
      {({ sources }) => (
        <ul className={styles.sources}>
          {sources.map(({ source, configured, missing_variables }) => (
            <li key={source} className={styles.source}>
              <b>{sourceName(source)}</b>
              <Status tone={configured ? 'ok' : 'muted'}>
                {configured
                  ? 'Configured'
                  : `Not configured: set ${missing_variables.join(' and ')} in the environment of the server`}
              </Status>
            </li>
          ))}
        </ul>
      )}
    </QueryView>
  );
}
