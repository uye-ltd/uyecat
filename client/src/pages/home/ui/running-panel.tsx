import type { ReactNode } from 'react';

import { currentSteps, JobAnnouncer, jobState, jobTitle, SourceProgress } from '@/entities/job';
import type { Overview } from '@/entities/overview';
import { JobActions } from '@/features/control-job';
import { formatCount } from '@/shared/lib/time';
import { Panel, Status } from '@/shared/ui';

import { JobLink } from './job-link';

import styles from './running-panel.module.css';

const SHOWN = 6;

function countsWords({ running, queued, waiting, paused }: Overview['counts']): string {
  return [
    `${formatCount(running)} running`,
    `${formatCount(queued)} queued`,
    ...(waiting > 0 ? [`${formatCount(waiting)} waiting`] : []),
    ...(paused > 0 ? [`${formatCount(paused)} paused`] : []),
  ].join(', ');
}

/** The head of the queue with how far each source has come. */
export function RunningPanel({
  jobs,
  counts,
  fresh,
}: {
  readonly jobs: Overview['jobs'];
  readonly counts: Overview['counts'];
  /** Nothing has been collected yet. */
  readonly fresh: boolean;
}): ReactNode {
  const titled = jobs.map((job) => ({ ...job, title: jobTitle(job) }));
  return (
    <Panel title="Running and queued" aside={countsWords(counts)}>
      {jobs.length === 0 && (
        <p className={styles.empty}>
          {fresh
            ? 'Nothing is collected yet. Write the sentence above, press Preview, then Start. The catalog appears after the first job.'
            : 'No job is queued.'}
        </p>
      )}
      <ul className={styles.list}>
        {titled.slice(0, SHOWN).map((job) => (
          <li key={job.id} aria-label={job.title}>
            <div className={styles.head}>
              <b>
                <JobLink id={job.id}>{job.title}</JobLink>
              </b>
              <Status tone={jobState(job.state).tone}>{jobState(job.state).text}</Status>
              <JobActions job={job} title={job.title} onlyPausing />
            </div>
            <SourceProgress steps={currentSteps(job.steps)} />
          </li>
        ))}
      </ul>
      {counts.total > SHOWN && (
        <p className={styles.empty}>
          {formatCount(counts.total - Math.min(SHOWN, jobs.length))} more in the queue.
        </p>
      )}
      <JobAnnouncer
        jobs={titled.map(({ id, title, state }) => ({ id, title, state: jobState(state).text }))}
      />
    </Panel>
  );
}
