import type { ReactNode } from 'react';

import type { Prefill } from '@/entities/collection';
import { JobForm } from '@/features/create-job';
import { VisuallyHidden } from '@/shared/ui';

/** A job filled in by what led here: previewed at once, started only by the user. */
export function NewJobPage({
  prefill,
  onCreated,
}: {
  readonly prefill: Prefill | undefined;
  readonly onCreated: (jobId: string) => void;
}): ReactNode {
  return (
    <>
      {/* The form is headed by the same words. */}
      <h1>
        <VisuallyHidden>New job</VisuallyHidden>
      </h1>
      <JobForm
        key={JSON.stringify(prefill)}
        prefill={prefill}
        onCreated={(job) => {
          onCreated(job.id);
        }}
      />
    </>
  );
}
