import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type { ReactNode } from 'react';

import { overviewQueries, useOverviewRepository } from '@/entities/overview';
import type { Notifications } from '@/entities/overview';
import { getErrorMessage } from '@/shared/api';
import { formatMoment } from '@/shared/lib/time';
import { Button, QueryView, Status } from '@/shared/ui';

import styles from './build-state.module.css';

function words({ configured, pending, last_sent_at }: Notifications): string {
  if (!configured) {
    return 'Telegram is not configured: set UYECAT_NOTIFY_URL and UYECAT_NOTIFY_SECRET on the server.';
  }
  if (pending > 0) {
    return 'A message waits for a worker to send it.';
  }
  return last_sent_at === null
    ? 'Telegram is configured. No message has been sent yet.'
    : `Telegram is configured. Last message sent ${formatMoment(last_sent_at)}.`;
}

/** Whether messages reach Telegram, and a test message to see that they do. */
export function NotificationState(): ReactNode {
  const repository = useOverviewRepository();
  const client = useQueryClient();
  const query = useQuery(overviewQueries.notifications(repository));
  const send = useMutation({
    mutationFn: () => repository.sendTestNotification(),
    onSuccess: (state) => {
      client.setQueryData(overviewQueries.notifications(repository).queryKey, state);
    },
  });
  return (
    <QueryView query={query} loading="Loading the notifications" failure="Could not load them">
      {(state) => (
        <div className={styles.build}>
          <p aria-live="polite">{words(state)}</p>
          {state.configured && (
            <Button
              disabled={send.isPending}
              onClick={() => {
                send.mutate();
              }}
            >
              Send a test message
            </Button>
          )}
          {state.error !== null && <Status tone="danger">Last failure: {state.error}</Status>}
          {send.isError && (
            <p role="alert" className={styles.error}>
              {getErrorMessage(send.error)}
            </p>
          )}
        </div>
      )}
    </QueryView>
  );
}
