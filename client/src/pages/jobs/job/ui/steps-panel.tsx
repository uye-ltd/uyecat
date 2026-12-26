import type { ReactNode } from 'react';

import { counterLabel, errorWords, progressText, stepStatus } from '@/entities/job';
import type { Job, JobStep, SourceId } from '@/entities/job';
import type { SourceState } from '@/entities/overview';
import { formatCount } from '@/shared/lib/time';
import { Panel, ProgressBar, sourceName, Status } from '@/shared/ui';

import { advice, stepName } from './words';

import styles from './job-page.module.css';

function Counters({ counters }: { readonly counters: JobStep['counters'] }): ReactNode {
  const found = Object.entries(counters).filter(([key, value]) => key !== 'requests' && value > 0);
  return found.length === 0 ? null : (
    <dl className={styles.counters}>
      {found.map(([key, value]) => (
        <div key={key}>
          <dt>{counterLabel(key)}</dt>
          <dd>{formatCount(value)}</dd>
        </div>
      ))}
    </dl>
  );
}

/** What went wrong in words, with the raw text behind them. */
function ErrorText({ step }: { readonly step: JobStep }): ReactNode {
  const words = errorWords(step.error_kind, sourceName(step.source));
  return words === null ? (
    <p>{step.error}</p>
  ) : (
    <>
      <p>{words}</p>
      <details>
        <summary>Details</summary>
        {step.error}
      </details>
    </>
  );
}

function Step({
  step,
  state,
}: {
  readonly step: JobStep;
  readonly state: SourceState | undefined;
}): ReactNode {
  const { text, tone } = stepStatus(step);
  const done = step.state === 'succeeded';
  return (
    <li className={styles.step}>
      <p className={styles.line}>
        <b>{stepName(step)}</b>
        <Status tone={tone}>{text}</Status>
      </p>
      <ProgressBar
        label={`${sourceName(step.source)}, ${stepName(step)}`}
        done={done ? 1 : step.done}
        total={done ? 1 : (step.total ?? 0) || 100}
        waiting={step.state === 'waiting'}
      />
      <p className={styles.line}>
        <span>{progressText(step)}</span>
        <span>
          {formatCount(step.requests)} {step.requests === 1 ? 'request' : 'requests'}
        </span>
      </p>
      {step.error !== null && (
        <div className={styles.error}>
          <ErrorText step={step} />
          <p>
            {step.state === 'failed' ? advice(step.source, state) : 'It is tried again by itself.'}
          </p>
        </div>
      )}
      <Counters counters={step.counters} />
    </li>
  );
}

/** The steps of each source with what they have found. */
export function StepsPanels({
  job,
  sources,
}: {
  readonly job: Job;
  readonly sources: readonly SourceState[];
}): ReactNode {
  const state = (source: SourceId) => sources.find((found) => found.source === source);
  return job.sources.map((source) => (
    <Panel key={source} title={sourceName(source)}>
      <ol className={styles.steps}>
        {job.steps
          .filter((step) => step.source === source)
          .map((step) => (
            <Step key={step.id} step={step} state={state(source)} />
          ))}
      </ol>
    </Panel>
  ));
}
