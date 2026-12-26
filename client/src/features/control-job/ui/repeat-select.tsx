import type { ReactNode } from 'react';

import type { Repeat } from '@/entities/job';
import { Select, useToast } from '@/shared/ui';

import { useSetRepeat } from '../model/use-job-actions';

const OPTIONS: readonly { readonly value: Repeat | 'never'; readonly label: string }[] = [
  { value: 'never', label: 'Never' },
  { value: 'day', label: 'Daily' },
  { value: 'week', label: 'Weekly' },
  { value: 'month', label: 'Monthly' },
];

/** How often the series of a job runs; "Never" stops it. */
export function RepeatSelect({
  jobId,
  title,
  repeat,
}: {
  readonly jobId: string;
  readonly title: string;
  readonly repeat: Repeat | null;
}): ReactNode {
  const toast = useToast();
  const change = useSetRepeat();
  return (
    <Select
      label={`Repeat: ${title}`}
      hideLabel
      options={OPTIONS}
      value={repeat ?? 'never'}
      disabled={change.isPending}
      onValueChange={(value) => {
        change.mutate(
          { id: jobId, repeat: value === 'never' ? null : value },
          {
            onSuccess: () => {
              toast({
                title: value === 'never' ? 'Repeat stopped' : 'Repeat changed',
                description: title,
              });
            },
          },
        );
      }}
    />
  );
}
