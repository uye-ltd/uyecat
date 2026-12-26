import { useQuery } from '@tanstack/react-query';
import type { ReactNode } from 'react';

import { jobQueries, useJobRepository } from '@/entities/job';
import { formatMoment } from '@/shared/lib/time';
import { Panel, QueryView } from '@/shared/ui';

import { eventWords } from './words';

import styles from './job-page.module.css';

/** What has happened to the job, the latest first. */
export function EventsPanel({
  jobId,
  moving,
}: {
  readonly jobId: string;
  readonly moving: boolean;
}): ReactNode {
  const events = useQuery(jobQueries.events(useJobRepository(), jobId, moving));
  return (
    <Panel title="Log">
      <QueryView query={events} loading="Loading the log" failure="Could not load the log">
        {(entries) => (
          <ol className={styles.events} reversed>
            {[...entries].reverse().map((event) => (
              <li key={event.id}>
                <time dateTime={event.at}>{formatMoment(event.at)}</time>
                <span>{eventWords(event)}</span>
              </li>
            ))}
          </ol>
        )}
      </QueryView>
    </Panel>
  );
}
