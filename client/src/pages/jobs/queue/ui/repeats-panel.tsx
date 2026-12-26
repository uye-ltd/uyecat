import { useQuery } from '@tanstack/react-query';
import type { ReactNode } from 'react';

import { isOver, jobQueries, titleOf, useJobRepository } from '@/entities/job';
import type { Job } from '@/entities/job';
import { RepeatSelect } from '@/features/control-job';
import { formatMoment } from '@/shared/lib/time';
import { Panel, QueryView } from '@/shared/ui';

import { JobLink } from './job-link';

import styles from './queue-page.module.css';

function nextRun({ next_run_at, state }: Job): string {
  if (next_run_at !== null) {
    return `Next run ${formatMoment(next_run_at)}`;
  }
  return isOver(state) ? 'No next run' : 'The next run is set when this one ends';
}

/** The series that run again, with how often. */
export function RepeatsPanel(): ReactNode {
  const repeats = useQuery(jobQueries.repeats(useJobRepository()));
  return (
    <Panel title="Repeats">
      <QueryView query={repeats} loading="Loading repeats" failure="Could not load repeats">
        {({ items }) =>
          items.length === 0 ? (
            <p className={styles.empty}>No job repeats.</p>
          ) : (
            <ul className={styles.list}>
              {items.map((job) => (
                <li key={job.id} aria-label={titleOf(job)} className={styles.line}>
                  <b className={styles.title}>
                    <JobLink id={job.id}>{titleOf(job)}</JobLink>
                  </b>
                  <span>{nextRun(job)}</span>
                  <RepeatSelect jobId={job.id} title={titleOf(job)} repeat={job.repeat} />
                </li>
              ))}
            </ul>
          )
        }
      </QueryView>
    </Panel>
  );
}
