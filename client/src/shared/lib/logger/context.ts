import { createRequiredContext } from '@/shared/lib/react';

import type { Logger } from './logger';

const { Provider, useValue } = createRequiredContext<Logger>('LoggerContext');

/** Provides the application logger to components. */
export const LoggerProvider = Provider;

/** Returns the logger from the nearest `LoggerProvider`. */
export const useLogger = useValue;
