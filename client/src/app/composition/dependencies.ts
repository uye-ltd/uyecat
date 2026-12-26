import { MutationCache, QueryCache, QueryClient } from '@tanstack/react-query';

import { createHttpCollectionRepository } from '@/entities/collection';
import type { CollectionRepository } from '@/entities/collection';
import { createHttpCurationRepository } from '@/entities/curation';
import type { CurationRepository } from '@/entities/curation';
import { createHttpJobRepository } from '@/entities/job';
import type { JobRepository } from '@/entities/job';
import { createHttpLibraryRepository } from '@/entities/library';
import type { LibraryRepository } from '@/entities/library';
import { createHttpMatchRepository } from '@/entities/match';
import type { MatchRepository } from '@/entities/match';
import { createHttpOverviewRepository } from '@/entities/overview';
import type { OverviewRepository } from '@/entities/overview';
import { createHttpPlayerTokenRepository, createPlayer } from '@/entities/playback';
import type { Player } from '@/entities/playback';
import { createHttpSettingsRepository } from '@/entities/scan-setting';
import type { SettingsRepository } from '@/entities/scan-setting';
import { createHttpSessionRepository, sessionQueries } from '@/entities/session';
import type { SessionRepository } from '@/entities/session';
import { createHttpSpotifyRepository } from '@/entities/spotify';
import type { SpotifyRepository, SpotifyReturn } from '@/entities/spotify';
import { createApiClient, getProblemCode, isApiError, isTransientError } from '@/shared/api';
import type { AppConfig } from '@/shared/config';
import type { Logger } from '@/shared/lib/logger';

/** Everything the component tree needs from the outside world. */
export interface AppDependencies {
  readonly logger: Logger;
  readonly queryClient: QueryClient;
  readonly sessionRepository: SessionRepository;
  readonly overviewRepository: OverviewRepository;
  readonly jobRepository: JobRepository;
  readonly collectionRepository: CollectionRepository;
  readonly libraryRepository: LibraryRepository;
  readonly matchRepository: MatchRepository;
  readonly curationRepository: CurationRepository;
  readonly settingsRepository: SettingsRepository;
  readonly spotifyRepository: SpotifyRepository;
  readonly player: Player;
  /** What Spotify sent back, when the application was opened on the callback page. */
  readonly spotifyReturn: SpotifyReturn | null;
}

/** Whether an error says that the session no longer opens the application. */
function isSessionError(error: unknown): boolean {
  return isApiError(error, 401) || getProblemCode(error) === 'editor_required';
}

/** Creates a query client that logs failed queries and mutations. */
function createQueryClient(
  logger: Logger,
  onSessionError: (client: QueryClient) => void = () => undefined,
): QueryClient {
  const check = (error: unknown): void => {
    if (isSessionError(error)) {
      onSessionError(client);
    }
  };
  const client: QueryClient = new QueryClient({
    queryCache: new QueryCache({
      onError: (error, query) => {
        logger.error('Query failed', { error, queryKey: query.queryKey });
        check(error);
      },
    }),
    mutationCache: new MutationCache({
      onError: (error, _variables, _context, mutation) => {
        logger.error('Mutation failed', { error, mutationKey: mutation.options.mutationKey });
        check(error);
      },
    }),
    defaultOptions: {
      mutations: { networkMode: 'always' },
      queries: {
        staleTime: 30_000,
        // Offline, a request fails and says so rather than waiting unseen.
        networkMode: 'always',
        // Client errors, missing entities, and invalid responses fail the same way on every attempt.
        retry: (failureCount, error) => failureCount < 1 && isTransientError(error),
      },
    },
  });
  return client;
}

/** Composition root: binds ports to adapters for the running application. */
export function createDependencies(
  config: AppConfig,
  logger: Logger,
  spotifyReturn: SpotifyReturn | null = null,
): AppDependencies {
  const apiClient = createApiClient({ baseUrl: config.apiBaseUrl });
  const sessionRepository = createHttpSessionRepository(apiClient);
  return {
    logger,
    // The session is over or lost its role: read it again, so the gate says so.
    queryClient: createQueryClient(logger, (client) => {
      void client.invalidateQueries(sessionQueries.me(sessionRepository));
    }),
    sessionRepository,
    overviewRepository: createHttpOverviewRepository(apiClient),
    jobRepository: createHttpJobRepository(apiClient),
    collectionRepository: createHttpCollectionRepository(apiClient),
    libraryRepository: createHttpLibraryRepository(apiClient),
    matchRepository: createHttpMatchRepository(apiClient),
    curationRepository: createHttpCurationRepository(apiClient),
    settingsRepository: createHttpSettingsRepository(apiClient),
    spotifyRepository: createHttpSpotifyRepository(apiClient),
    player: createPlayer(createHttpPlayerTokenRepository(apiClient)),
    spotifyReturn,
  };
}
