import type { ReactNode } from 'react';

import { APP_NAME } from '@/shared/config';
import { CenteredScreen } from '@/shared/ui';

/** Shown to a signed-in account without the role. */
export function NoAccessPage({ onSignOut }: { readonly onSignOut: ReactNode }): ReactNode {
  return (
    <CenteredScreen>
      <h1>No access</h1>
      <p>Your account has no access to {APP_NAME}. Ask an administrator for the role.</p>
      {onSignOut}
    </CenteredScreen>
  );
}
