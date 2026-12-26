import { useState } from 'react';
import type { ReactNode, RefObject } from 'react';

import { isOver } from '@/entities/job';
import type { Job, JobState, StepLike } from '@/entities/job';
import { Button, ConfirmDialog, useToast } from '@/shared/ui';

import { useJobAction } from '../model/use-job-actions';
import type { JobAction } from '../model/use-job-actions';

import styles from './job-actions.module.css';

/** A job as far as its actions go. */
export interface Actionable {
  readonly id: string;
  readonly state: JobState;
  readonly steps: readonly StepLike[];
}

const DONE: Readonly<Record<JobAction, string>> = {
  pause: 'Pause asked for',
  resume: 'Continued',
  cancel: 'Cancel asked for',
  runAgain: 'Queued again',
};

/** Which actions make sense now: a step asked to pause can be taken back. */
function offers({ state, steps }: Actionable) {
  const open = steps.filter((step) => !isOver(step.state));
  return {
    over: isOver(state),
    pause: open.some((step) => step.state !== 'paused' && step.stop_request === null),
    resume: open.some((step) => step.state === 'paused' || step.stop_request === 'pause'),
  };
}

/**
 * Pause, continue and cancel of one job, and running a finished one again. The buttons are named
 * with the job, since a page shows many of them.
 */
export function JobActions({
  job,
  title,
  onlyPausing = false,
  focusAfterCancel,
  onRunAgain,
}: {
  readonly job: Actionable;
  readonly title: string;
  /** Leaves out the cancel, where a row has no room for it. */
  readonly onlyPausing?: boolean | undefined;
  /** Gets the focus when the cancel button is gone. */
  readonly focusAfterCancel?: RefObject<HTMLElement | null> | undefined;
  readonly onRunAgain?: ((created: Job) => void) | undefined;
}): ReactNode {
  const [asking, setAsking] = useState(false);
  const toast = useToast();
  const change = useJobAction((action, changed) => {
    toast({ title: DONE[action], description: title });
    if (action === 'cancel') {
      setAsking(false);
      focusAfterCancel?.current?.focus();
    }
    if (action === 'runAgain') {
      onRunAgain?.(changed);
    }
  });
  const { over, pause, resume } = offers(job);
  const run = (action: JobAction) => () => {
    change.mutate({ action, id: job.id });
  };
  const key = (action: JobAction, label: string) => (
    <Button aria-label={`${label}: ${title}`} disabled={change.isPending} onClick={run(action)}>
      {label}
    </Button>
  );
  return (
    <span className={styles.actions}>
      {pause && key('pause', 'Pause')}
      {resume && key('resume', 'Continue')}
      {over && onRunAgain !== undefined && key('runAgain', 'Run again')}
      {!over && !onlyPausing && (
        <Button
          variant="danger"
          aria-label={`Cancel: ${title}`}
          onClick={() => {
            setAsking(true);
          }}
        >
          Cancel
        </Button>
      )}
      <ConfirmDialog
        open={asking}
        onOpenChange={setAsking}
        title="Cancel the job?"
        description={`“${title}” ends for good. What it has stored stays. A repeat stays too.`}
        confirmLabel="Cancel the job"
        danger
        pending={change.isPending}
        onConfirm={run('cancel')}
      />
    </span>
  );
}
