import { useQuery } from '@tanstack/react-query';
import type { ReactNode } from 'react';

import { overviewQueries, useOverviewRepository } from '@/entities/overview';
import { getErrorMessage } from '@/shared/api';
import { ErrorState, Spinner, Status, VisuallyHidden } from '@/shared/ui';

import { AttentionPanel } from './attention-panel';
import { CatalogPanel } from './catalog-panel';
import { QuotasPanel } from './quotas-panel';
import { SourcesPanel } from './sources-panel';

import styles from './home-page.module.css';

/** The dashboard: what the sources are up to, the catalog build and what needs the user. */
export function HomePage(): ReactNode {
  const overview = useQuery(overviewQueries.current(useOverviewRepository()));
  const { data } = overview;

  return (
    <>
      <h1>
        <VisuallyHidden>Dashboard</VisuallyHidden>
      </h1>
      {data === undefined && !overview.isError && <Spinner label="Loading the dashboard" />}
      {data === undefined && overview.isError && (
        <ErrorState
          title="Could not load the dashboard"
          message={getErrorMessage(overview.error)}
          onRetry={() => {
            void overview.refetch();
          }}
        />
      )}
      {data !== undefined && (
        <>
          {overview.isError && (
            <p role="alert" className={styles.stale}>
              <Status tone="warning">Not up to date. {getErrorMessage(overview.error)}</Status>
            </p>
          )}
          <div className={styles.grid}>
            <div className={styles.column}>
              <SourcesPanel sources={data.sources} counts={data.counts} />
            </div>
            <div className={styles.column}>
              <QuotasPanel sources={data.sources} />
              <AttentionPanel items={data.attention} />
              <CatalogPanel build={data.build} />
            </div>
          </div>
        </>
      )}
    </>
  );
}
