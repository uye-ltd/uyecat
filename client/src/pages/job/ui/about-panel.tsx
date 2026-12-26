import type { ReactNode } from 'react';

import type { Job, SourceId } from '@/entities/job';
import { formatCount, formatMoment } from '@/shared/lib/time';
import { Panel, sourceName } from '@/shared/ui';

import styles from './job-page.module.css';

/** Whom or what each source takes the job to be about. */
function Subject({ job, source }: { readonly job: Job; readonly source: SourceId }): ReactNode {
  const subject = job.subjects[source];
  if (subject === undefined) {
    return 'Your library';
  }
  return (
    <>
      {subject.url === '' ? (
        subject.name
      ) : (
        <a href={subject.url} target="_blank" rel="noreferrer">
          {subject.name}
        </a>
      )}
      {source === 'discogs' && `, looked up ${formatMoment(job.created_at)}`}
    </>
  );
}

/** The price of the preview against what has been asked, of one source. */
function requests({ steps }: Job, source: SourceId): string {
  const own = steps.filter((step) => step.source === source);
  const spent = own.reduce((sum, step) => sum + step.requests, 0);
  const estimate = own.find((step) => step.estimated_requests !== null)?.estimated_requests;
  const against =
    estimate === null || estimate === undefined
      ? 'no estimate'
      : `${formatCount(estimate)} estimated`;
  return `${formatCount(spent)} sent, ${against}`;
}

function options({ options: chosen }: Job, source: SourceId): string {
  return Object.entries(chosen[source] ?? {})
    .filter(([, value]) => value !== null && value !== false)
    .map(([name, value]) => {
      const words = name.replaceAll('_', ' ');
      return value === true ? words : `${words}: ${String(value).replaceAll('_', ' ')}`;
    })
    .join('; ');
}

/** What was asked, when, and what it has cost. */
export function AboutPanel({ job }: { readonly job: Job }): ReactNode {
  return (
    <Panel title="About this job">
      <dl className={styles.list}>
        {job.sources.map((source) => (
          <div key={source} className={styles.pair}>
            <dt>{sourceName(source)}</dt>
            <dd>
              <Subject job={job} source={source} />
              <span className={styles.note}>Requests: {requests(job, source)}</span>
              <span className={styles.note}>{options(job, source)}</span>
            </dd>
          </div>
        ))}
        <dt>Queued</dt>
        <dd>{formatMoment(job.created_at)}</dd>
        {job.finished_at !== null && (
          <>
            <dt>Ended</dt>
            <dd>{formatMoment(job.finished_at)}</dd>
          </>
        )}
        {job.next_run_at !== null && (
          <>
            <dt>Next run</dt>
            <dd>{formatMoment(job.next_run_at)}</dd>
          </>
        )}
      </dl>
    </Panel>
  );
}
