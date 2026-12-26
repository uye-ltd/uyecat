import { useMutation, useQueryClient } from '@tanstack/react-query';

import { jobQueries, useJobRepository } from '@/entities/job';
import type { Job, NewJob } from '@/entities/job';
import { overviewQueries, useOverviewRepository } from '@/entities/overview';

/** Queues a job and reads the queue again. */
export function useCreateJob(onCreated: (job: Job) => void) {
  const repository = useJobRepository();
  const overview = useOverviewRepository();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (job: NewJob) => repository.create(job),
    onSuccess: (job) => {
      void queryClient.invalidateQueries({ queryKey: jobQueries.all });
      void queryClient.invalidateQueries({ queryKey: overviewQueries.current(overview).queryKey });
      onCreated(job);
    },
  });
}
