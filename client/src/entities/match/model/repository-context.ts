import { createRequiredContext } from '@/shared/lib/react';

import type { MatchRepository } from './match';

const { Provider, useValue } = createRequiredContext<MatchRepository>('MatchRepositoryContext');

/** Provides the match repository; the application wires the adapter here. */
export const MatchRepositoryProvider = Provider;

/** Returns the match repository from the nearest provider. */
export const useMatchRepository = useValue;
