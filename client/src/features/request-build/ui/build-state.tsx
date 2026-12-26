import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type { ReactNode } from 'react';

import { overviewQueries, useOverviewRepository } from '@/entities/overview';
import type { CatalogBuild } from '@/entities/overview';
import { getErrorMessage } from '@/shared/api';
import { formatMoment } from '@/shared/lib/time';
import { Button, Status } from '@/shared/ui';

import styles from './build-state.module.css';

const REASONS: Readonly<Record<CatalogBuild['reasons'][number], string>> = {
  first: 'it has never been built',
  rules: 'the way it is built has changed',
  sources: 'new data is stored',
  decisions: 'you have decided on matches',
};

function words({ running_since, requested_at, due, built_at, reasons }: CatalogBuild): string {
  if (running_since !== null) {
    return `The catalog is being built, since ${formatMoment(running_since)}.`;
  }
  if (requested_at !== null) {
    return 'A build is asked for and waits for a worker.';
  }
  if (built_at === null) {
    return 'The catalog has not been built yet.';
  }
  const last = `Last built ${formatMoment(built_at)}.`;
  return due
    ? `${last} It is behind: ${reasons.map((reason) => REASONS[reason]).join(', ')}.`
    : `${last} Up to date.`;
}

/** Where the catalog build stands, with the way to ask for one now. */
export function BuildState(): ReactNode {
  const repository = useOverviewRepository();
  const client = useQueryClient();
  const build = useQuery(overviewQueries.current(repository)).data?.build;
  const request = useMutation({
    mutationFn: () => repository.requestBuild(),
    onSuccess: () =>
      client.invalidateQueries({ queryKey: overviewQueries.current(repository).queryKey }),
  });
  if (build === undefined) {
    return null;
  }
  const waiting = build.running_since !== null || build.requested_at !== null;
  return (
    <div className={styles.build}>
      <p aria-live="polite">{words(build)}</p>
      <Button
        disabled={waiting || request.isPending}
        onClick={() => {
          request.mutate();
        }}
      >
        Build now
      </Button>
      {build.error !== null && <Status tone="danger">The last build failed: {build.error}</Status>}
      {request.isError && (
        <p role="alert" className={styles.error}>
          {getErrorMessage(request.error)}
        </p>
      )}
    </div>
  );
}
