import { createRequiredContext } from '@/shared/lib/react';

import type { JobRepository } from './repository';

const { Provider, useValue } = createRequiredContext<JobRepository>('JobRepositoryContext');

/** Provides the job repository; the application wires the adapter here. */
export const JobRepositoryProvider = Provider;

/** Returns the job repository from the nearest provider. */
export const useJobRepository = useValue;
