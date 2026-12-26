import type { ReactNode } from 'react';

import { APP_NAME, AUTH_PATHS, authUrl } from '@/shared/config';
import { ButtonLink, CenteredScreen } from '@/shared/ui';

/** Shown to a signed-out visitor; signing in comes back to the path `next`. */
export function SignInRequiredPage({ next }: { readonly next: string }): ReactNode {
  return (
    <CenteredScreen>
      <h1>{APP_NAME}</h1>
      <p>Your music catalog. Sign in to open it.</p>
      <ButtonLink variant="primary" href={authUrl(AUTH_PATHS.signIn, next)}>
        Sign in
      </ButtonLink>
    </CenteredScreen>
  );
}
