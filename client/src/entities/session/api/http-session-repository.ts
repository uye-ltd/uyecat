import { isApiError, meProfile } from '@/shared/api';
import type { ApiClient } from '@/shared/api';
import { AUTH_PATHS } from '@/shared/config';

import type { SessionRepository } from '../model/repository';

/** Session repository backed by `/api/v1/me`; the session itself is a cookie of the gateway, which also ends it. */
export function createHttpSessionRepository(client: ApiClient): SessionRepository {
  return {
    me: async () => {
      try {
        const { data } = await meProfile({ client, throwOnError: true });
        return { status: 'editor', username: data.username ?? 'editor', roles: data.roles };
      } catch (error) {
        if (isApiError(error, 401)) {
          return { status: 'anonymous' };
        }
        if (isApiError(error, 403)) {
          return { status: 'forbidden' };
        }
        throw error;
      }
    },
    signOut: async () => {
      await client.post({ url: AUTH_PATHS.signOut, throwOnError: true });
    },
  };
}
