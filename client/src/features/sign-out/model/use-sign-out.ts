import { useMutation, useQueryClient } from '@tanstack/react-query';

import { sessionQueries, useSessionRepository } from '@/entities/session';

/** Ends the session and forgets everything loaded with it, so the application asks to sign in. */
export function useSignOut() {
  const repository = useSessionRepository();
  const queryClient = useQueryClient();
  return useMutation({
    mutationKey: ['sign-out'],
    mutationFn: () => repository.signOut(),
    onSuccess: async () => {
      // The session goes first: that closes the screens, which would ask for their data again.
      await queryClient.resetQueries({ queryKey: sessionQueries.me(repository).queryKey });
      queryClient.removeQueries({ type: 'inactive' });
    },
  });
}
