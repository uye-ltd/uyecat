import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type { ReactNode } from 'react';

import { overviewQueries, useOverviewRepository } from '@/entities/overview';
import type { Reparse } from '@/entities/overview';
import { getErrorMessage } from '@/shared/api';
import { formatCount, formatMoment } from '@/shared/lib/time';
import { Button, ProgressBar, QueryView, Status } from '@/shared/ui';

import styles from './build-state.module.css';

function words({ running_since, requested_at, finished_at, done }: Reparse): string {
  if (running_since !== null) {
    return `Parsing stored responses, since ${formatMoment(running_since)}.`;
  }
  if (requested_at !== null) {
    return 'Asked for, and waits for a worker.';
  }
  if (finished_at === null) {
    return 'Stored responses have not been parsed again from here.';
  }
  return `Last run ended ${formatMoment(finished_at)}, after ${formatCount(done)} responses.`;
}

function Progress({ run }: { readonly run: Reparse }): ReactNode {
  if (run.running_since === null || run.total === null) {
    return null;
  }
  return (
    <div className={styles.progress}>
      <ProgressBar label="Parsing progress" done={run.done} total={run.total} />
      <span>
        {formatCount(run.done)} of {formatCount(run.total)} responses
      </span>
    </div>
  );
}

/** Parsing the stored responses again with the current parsers, done by the worker. */
export function ReparseState(): ReactNode {
  const repository = useOverviewRepository();
  const client = useQueryClient();
  const query = useQuery(overviewQueries.reparse(repository));
  const request = useMutation({
    mutationFn: () => repository.requestReparse(),
    onSuccess: (run) => {
      client.setQueryData(overviewQueries.reparse(repository).queryKey, run);
    },
  });
  return (
    <QueryView query={query} loading="Loading the parser" failure="Could not load its state">
      {(run) => (
        <div className={styles.build}>
          <p aria-live="polite">{words(run)}</p>
          <Button
            disabled={run.requested_at !== null || run.running_since !== null || request.isPending}
            onClick={() => {
              request.mutate();
            }}
          >
            Parse stored responses again
          </Button>
          <Progress run={run} />
          {run.error !== null && <Status tone="danger">The last run failed: {run.error}</Status>}
          {request.isError && (
            <p role="alert" className={styles.error}>
              {getErrorMessage(request.error)}
            </p>
          )}
        </div>
      )}
    </QueryView>
  );
}
