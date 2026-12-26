import { createRequiredContext } from '@/shared/lib/react';

import type { OverviewRepository } from './repository';

const { Provider, useValue } = createRequiredContext<OverviewRepository>(
  'OverviewRepositoryContext',
);

/** Provides the overview repository; the application wires the adapter here. */
export const OverviewRepositoryProvider = Provider;

/** Returns the overview repository from the nearest provider. */
export const useOverviewRepository = useValue;
