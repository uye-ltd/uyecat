import { useState } from 'react';
import type { ReactNode } from 'react';

import { VisuallyHidden } from '@/shared/ui';

/** A job as far as its changes are told. */
export interface Announced {
  readonly id: string;
  readonly title: string;
  readonly state: string;
}

/**
 * Says to a screen reader when a job changes its state. Progress is not said: it moves every few
 * seconds.
 */
export function JobAnnouncer({ jobs }: { readonly jobs: readonly Announced[] }): ReactNode {
  const [seen, setSeen] = useState(jobs);
  const [message, setMessage] = useState('');
  const key = (list: readonly Announced[]) => list.map((job) => `${job.id} ${job.state}`).join();
  if (key(jobs) !== key(seen)) {
    const before = new Map(seen.map((job) => [job.id, job.state]));
    const changed = jobs.filter((job) => before.has(job.id) && before.get(job.id) !== job.state);
    setSeen(jobs);
    setMessage(changed.map((job) => `${job.title}: ${job.state}.`).join(' '));
  }
  return (
    <VisuallyHidden>
      <span aria-live="polite">{message}</span>
    </VisuallyHidden>
  );
}
