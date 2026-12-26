import { settingsChange, settingsShow } from '@/shared/api';
import type { ApiClient } from '@/shared/api';

import type { SettingsRepository } from '../model/repository';

/** Settings repository backed by `/api/v1/settings`. */
export function createHttpSettingsRepository(client: ApiClient): SettingsRepository {
  return {
    read: async () => (await settingsShow({ client, throwOnError: true })).data,
    change: async (body) => (await settingsChange({ client, body, throwOnError: true })).data,
  };
}
