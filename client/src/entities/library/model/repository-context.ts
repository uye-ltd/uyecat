import { createRequiredContext } from '@/shared/lib/react';

import type { LibraryRepository } from './library';

const { Provider, useValue } = createRequiredContext<LibraryRepository>('LibraryRepositoryContext');

/** Provides the library repository; the application wires the adapter here. */
export const LibraryRepositoryProvider = Provider;

/** Returns the library repository from the nearest provider. */
export const useLibraryRepository = useValue;
