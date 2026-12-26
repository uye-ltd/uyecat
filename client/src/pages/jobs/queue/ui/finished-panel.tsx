import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import type { ReactNode } from 'react';

import { jobQueries, jobState, titleOf, useJobRepository } from '@/entities/job';
import { JobActions } from '@/features/control-job';
import { formatCount, formatMoment } from '@/shared/lib/time';
import { Button, Panel, QueryView, Status } from '@/shared/ui';

import { JobLink } from './job-link';

import styles from './queue-page.module.css';

const PAGE = 20;

/** The jobs that are over, the latest first, a page at a time. */
export function FinishedPanel({
  onOpenJob,
}: {
  readonly onOpenJob: (id: string) => void;
}): ReactNode {
  const [offset, setOffset] = useState(0);
  const finished = useQuery(jobQueries.finished(useJobRepository(), offset, PAGE));
  return (
    <Panel title="Finished">
      <QueryView
        query={finished}
        loading="Loading finished jobs"
        failure="Could not load finished jobs"
      >
        {({ items, total }) => (
          <>
            {total === 0 && <p className={styles.empty}>No job is over yet.</p>}
            <ul className={styles.list}>
              {items.map((job) => (
                <li key={job.id} aria-label={titleOf(job)} className={styles.line}>
                  <b className={styles.title}>
                    <JobLink id={job.id}>{titleOf(job)}</JobLink>
                  </b>
                  <Status tone={jobState(job.state).tone}>{jobState(job.state).text}</Status>
                  <span>{job.finished_at === null ? '' : formatMoment(job.finished_at)}</span>
                  <JobActions
                    job={job}
                    title={titleOf(job)}
                    onRunAgain={(created) => {
                      onOpenJob(created.id);
                    }}
                  />
                </li>
              ))}
            </ul>
            {total > PAGE && (
              <div className={styles.pages}>
                <Button
                  disabled={offset === 0}
                  focusableWhenDisabled
                  onClick={() => {
                    setOffset(Math.max(0, offset - PAGE));
                  }}
                >
                  Newer
                </Button>
                <span aria-live="polite">
                  {formatCount(offset + 1)} to {formatCount(Math.min(total, offset + PAGE))} of{' '}
                  {formatCount(total)}
                </span>
                <Button
                  disabled={offset + PAGE >= total}
                  focusableWhenDisabled
                  onClick={() => {
                    setOffset(offset + PAGE);
                  }}
                >
                  Older
                </Button>
              </div>
            )}
          </>
        )}
      </QueryView>
    </Panel>
  );
}
