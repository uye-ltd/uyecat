import { createRequiredContext } from '@/shared/lib/react';

import type { SettingsRepository } from './repository';

const { Provider, useValue } = createRequiredContext<SettingsRepository>(
  'SettingsRepositoryContext',
);

/** Provides the settings repository; the application wires the adapter here. */
export const SettingsRepositoryProvider = Provider;

/** Returns the settings repository from the nearest provider. */
export const useSettingsRepository = useValue;
