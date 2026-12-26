import { useQuery } from '@tanstack/react-query';
import { useRef } from 'react';
import type { ReactNode } from 'react';

import {
  isOver,
  JobAnnouncer,
  jobQueries,
  jobState,
  titleOf,
  useJobRepository,
} from '@/entities/job';
import type { Job } from '@/entities/job';
import { overviewQueries, useOverviewRepository } from '@/entities/overview';
import { JobActions, RepeatSelect } from '@/features/control-job';
import { isApiError } from '@/shared/api';
import { EmptyState, QueryView, sourceName, Status } from '@/shared/ui';

import { AboutPanel } from './about-panel';
import { EventsPanel } from './events-panel';
import { StepsPanels } from './steps-panel';

import styles from './job-page.module.css';

function Details({
  job,
  onOpenJob,
}: {
  readonly job: Job;
  readonly onOpenJob: (id: string) => void;
}): ReactNode {
  // The sources say why a step may have failed.
  const overview = useQuery(overviewQueries.current(useOverviewRepository()));
  const actions = useRef<HTMLDivElement>(null);
  const title = titleOf(job);
  const { text, tone } = jobState(job.state);
  return (
    <>
      <div className={styles.header}>
        <h1>{title}</h1>
        <p>
          from {job.sources.map(sourceName).join(', ')} · <Status tone={tone}>{text}</Status>
        </p>
        <div ref={actions} tabIndex={-1} className={styles.actions}>
          <JobActions
            job={job}
            title={title}
            focusAfterCancel={actions}
            onRunAgain={(created) => {
              onOpenJob(created.id);
            }}
          />
          {job.goal !== 'bandcamp_release' && (
            <span className={styles.repeat}>
              <span aria-hidden="true">Repeat</span>
              <RepeatSelect jobId={job.id} title={title} repeat={job.repeat} />
            </span>
          )}
        </div>
      </div>
      <div className={styles.grid}>
        <div className={styles.column}>
          <StepsPanels job={job} sources={overview.data?.sources ?? []} />
        </div>
        <div className={styles.column}>
          <AboutPanel job={job} />
          <EventsPanel jobId={job.id} moving={!isOver(job.state)} />
        </div>
      </div>
      <JobAnnouncer jobs={[{ id: job.id, title, state: text }]} />
    </>
  );
}

/** One job: what it is, how far each source has come, what it found and what happened. */
export function JobPage({
  jobId,
  onOpenJob,
}: {
  readonly jobId: string;
  readonly onOpenJob: (id: string) => void;
}): ReactNode {
  const job = useQuery(jobQueries.detail(useJobRepository(), jobId));
  // A malformed id is refused as invalid, an unknown one as not found.
  if (isApiError(job.error, 404) || isApiError(job.error, 422)) {
    return (
      <EmptyState title="No such job">
        It may have been removed when the database was reset.
      </EmptyState>
    );
  }
  return (
    <QueryView query={job} loading="Loading the job" failure="Could not load the job">
      {(data) => <Details key={data.id} job={data} onOpenJob={onOpenJob} />}
    </QueryView>
  );
}
