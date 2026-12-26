import { createRequiredContext } from '@/shared/lib/react';

import type { CollectionRepository } from './collection';

const { Provider, useValue } = createRequiredContext<CollectionRepository>(
  'CollectionRepositoryContext',
);

/** Provides the collection repository; the application wires the adapter here. */
export const CollectionRepositoryProvider = Provider;

/** Returns the collection repository from the nearest provider. */
export const useCollectionRepository = useValue;
