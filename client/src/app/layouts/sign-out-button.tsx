import type { ReactNode } from 'react';

import { useSignOut } from '@/features/sign-out';
import { getErrorMessage } from '@/shared/api';
import { Button, useToast } from '@/shared/ui';

/** Ends the session; a failure is told in a toast. */
export function SignOutButton(): ReactNode {
  const signOut = useSignOut();
  const toast = useToast();
  return (
    <Button
      disabled={signOut.isPending}
      onClick={() => {
        signOut.mutate(undefined, {
          onError: (error) => {
            toast({
              title: 'Could not sign out',
              description: getErrorMessage(error),
              danger: true,
            });
          },
        });
      }}
    >
      Sign out
    </Button>
  );
}
