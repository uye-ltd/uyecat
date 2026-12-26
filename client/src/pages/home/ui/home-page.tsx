import { useQuery } from '@tanstack/react-query';
import type { ReactNode } from 'react';

import type { Job } from '@/entities/job';
import { overviewQueries, useOverviewRepository } from '@/entities/overview';
import type { Overview } from '@/entities/overview';
import { JobForm } from '@/features/create-job';
import { QueryView, useToast, VisuallyHidden } from '@/shared/ui';

import { AttentionPanel } from './attention-panel';
import { CollectionPanel } from './collection-panel';
import { QuotasPanel } from './quotas-panel';
import { RecentPanel } from './recent-panel';
import { RunningPanel } from './running-panel';
import { SourcesPanel } from './sources-panel';

import styles from './home-page.module.css';

function Dashboard({
  data,
  onOpenJob,
}: {
  readonly data: Overview;
  readonly onOpenJob: (id: string) => void;
}): ReactNode {
  const toast = useToast();
  const created = (job: Job): void => {
    toast({
      title: 'Job queued',
      action: {
        label: 'Open the job',
        onSelect: () => {
          onOpenJob(job.id);
        },
      },
    });
  };
  return (
    <div className={styles.grid}>
      <div className={styles.column}>
        <JobForm onCreated={created} />
        <RunningPanel
          jobs={data.jobs}
          counts={data.counts}
          fresh={data.counts.total === 0 && data.build.built_at === null}
        />
        <SourcesPanel sources={data.sources} />
      </div>
      <div className={styles.column}>
        <QuotasPanel sources={data.sources} />
        <AttentionPanel items={data.attention} />
        <RecentPanel builtAt={data.build.built_at} />
        <CollectionPanel build={data.build} />
      </div>
    </div>
  );
}

/** The dashboard: a new job, what runs, what the sources are up to and what is collected. */
export function HomePage({ onOpenJob }: { readonly onOpenJob: (id: string) => void }): ReactNode {
  const overview = useQuery(overviewQueries.current(useOverviewRepository()));
  return (
    <>
      <h1>
        <VisuallyHidden>Dashboard</VisuallyHidden>
      </h1>
      <QueryView
        query={overview}
        loading="Loading the dashboard"
        failure="Could not load the dashboard"
      >
        {(data) => <Dashboard data={data} onOpenJob={onOpenJob} />}
      </QueryView>
    </>
  );
}
