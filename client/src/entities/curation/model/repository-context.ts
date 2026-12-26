import { createRequiredContext } from '@/shared/lib/react';

import type { CurationRepository } from './repository';

const { Provider, useValue } = createRequiredContext<CurationRepository>(
  'CurationRepositoryContext',
);

/** Provides the curation repository; the application wires the adapter here. */
export const CurationRepositoryProvider = Provider;

/** Returns the curation repository from the nearest provider. */
export const useCurationRepository = useValue;
