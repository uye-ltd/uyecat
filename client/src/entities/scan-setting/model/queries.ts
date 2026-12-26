import { queryOptions } from '@tanstack/react-query';

import type { SettingsRepository } from './repository';

/** The scan settings. */
export const settingsQueries = {
  current: (repository: SettingsRepository) =>
    queryOptions({ queryKey: ['settings'], queryFn: () => repository.read() }),
};
