import { useQuery } from '@tanstack/react-query';
import { Outlet, useRouterState } from '@tanstack/react-router';
import type { ReactNode } from 'react';

import { sessionQueries, useSessionRepository } from '@/entities/session';
import { NoAccessPage } from '@/pages/no-access';
import { SignInRequiredPage } from '@/pages/sign-in-required';
import { getErrorMessage } from '@/shared/api';
import { CenteredScreen, ErrorState, Spinner } from '@/shared/ui';

import { AppShell } from './app-shell';
import { SignOutButton } from './sign-out-button';

/** Renders the matched page in the application frame for an editor, and otherwise says why it cannot. */
export function SessionGate(): ReactNode {
  const session = useQuery(sessionQueries.me(useSessionRepository()));
  const href = useRouterState({ select: (state) => state.location.href });

  if (session.data === undefined) {
    return (
      <CenteredScreen>
        {session.isError ? (
          <ErrorState
            title="Could not check your session"
            message={getErrorMessage(session.error)}
            onRetry={() => {
              void session.refetch();
            }}
          />
        ) : (
          <Spinner label="Checking your session" />
        )}
      </CenteredScreen>
    );
  }
  switch (session.data.status) {
    case 'anonymous':
      return <SignInRequiredPage next={href} />;
    case 'forbidden':
      return <NoAccessPage onSignOut={<SignOutButton />} />;
    case 'editor':
      return (
        <AppShell username={session.data.username}>
          <Outlet />
        </AppShell>
      );
  }
}
