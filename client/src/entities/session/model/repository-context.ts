import { createRequiredContext } from '@/shared/lib/react';

import type { SessionRepository } from './repository';

const { Provider, useValue } = createRequiredContext<SessionRepository>('SessionRepositoryContext');

/** Provides the session repository; the application wires the adapter here. */
export const SessionRepositoryProvider = Provider;

/** Returns the session repository from the nearest provider. */
export const useSessionRepository = useValue;
