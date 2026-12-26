import { createRequiredContext } from '@/shared/lib/react';

import type { SpotifyRepository } from './repository';

const { Provider, useValue } = createRequiredContext<SpotifyRepository>('SpotifyRepositoryContext');

/** Provides the Spotify repository; the application wires the adapter here. */
export const SpotifyRepositoryProvider = Provider;

/** Returns the Spotify repository from the nearest provider. */
export const useSpotifyRepository = useValue;
