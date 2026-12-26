import { useRouter } from '@tanstack/react-router';
import type { ErrorComponentProps } from '@tanstack/react-router';
import { useEffect } from 'react';
import type { ReactNode } from 'react';

import { getErrorMessage } from '@/shared/api';
import { useLogger } from '@/shared/lib/logger';
import { CenteredScreen, ErrorState } from '@/shared/ui';

/** Shown when a route fails to render; logs the error and offers a retry. */
export function RouteError({ error, reset }: ErrorComponentProps): ReactNode {
  const logger = useLogger();
  const router = useRouter();

  useEffect(() => {
    logger.error('Route failed', { error });
  }, [logger, error]);

  return (
    <CenteredScreen>
      <ErrorState
        title="Something went wrong"
        message={getErrorMessage(error)}
        onRetry={() => {
          reset();
          void router.invalidate();
        }}
      />
    </CenteredScreen>
  );
}
