import { useMutation, useQueryClient } from '@tanstack/react-query';

import { jobQueries, useJobRepository } from '@/entities/job';
import type { Job, JobPage, Repeat } from '@/entities/job';
import { overviewQueries, useOverviewRepository } from '@/entities/overview';
import { getErrorMessage } from '@/shared/api';
import { useToast } from '@/shared/ui';

/** Reads again everything a change of a job shows in, and says when the change was refused. */
function useAfterChange() {
  const overview = useOverviewRepository();
  const queryClient = useQueryClient();
  const toast = useToast();
  return {
    // A refusal too says that what is shown is old.
    onSettled: (): Promise<unknown> =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: jobQueries.all }),
        queryClient.invalidateQueries({ queryKey: overviewQueries.current(overview).queryKey }),
      ]),
    onError: (error: Error): void => {
      toast({ title: 'Not done', description: getErrorMessage(error), danger: true });
    },
  };
}

export type JobAction = 'pause' | 'resume' | 'cancel' | 'runAgain';

/** Pauses, continues, cancels or repeats a job by its id. */
export function useJobAction(onDone: (action: JobAction, job: Job) => void) {
  const repository = useJobRepository();
  const after = useAfterChange();
  return useMutation({
    mutationFn: ({ action, id }: { action: JobAction; id: string }) => repository[action](id),
    ...after,
    onSuccess: (job, { action }) => {
      onDone(action, job);
    },
  });
}

/** Sets or stops the repeat of the series of a job. */
export function useSetRepeat() {
  const repository = useJobRepository();
  return useMutation({
    mutationFn: ({ id, repeat }: { id: string; repeat: Repeat | null }) =>
      repository.setRepeat(id, repeat),
    ...useAfterChange(),
  });
}

/** Moves a job before another one in the queue, or last. */
export function useMoveJob() {
  const repository = useJobRepository();
  const queryClient = useQueryClient();
  const after = useAfterChange();
  return useMutation({
    mutationFn: ({ id, before }: { id: string; before: string | null }) =>
      repository.move(id, before),
    ...after,
    onSuccess: (queue: JobPage) => {
      queryClient.setQueryData(jobQueries.queue(repository).queryKey, queue);
    },
  });
}
