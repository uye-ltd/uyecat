import { queryOptions } from '@tanstack/react-query';

import type { SpotifyRepository } from './repository';
import type { SpotifyReturn } from './spotify';

/** The login, and the one exchange of a return: a state serves once, so it is never repeated. */
export const spotifyQueries = {
  login: (repository: SpotifyRepository) =>
    queryOptions({
      queryKey: ['spotify', 'login'],
      queryFn: () => repository.read(),
    }),
  finish: (repository: SpotifyRepository, sent: SpotifyReturn) =>
    queryOptions({
      queryKey: ['spotify', 'finish', sent.state],
      queryFn: async () => {
        await repository.finish(sent);
        return true;
      },
      retry: false,
      staleTime: Infinity,
      gcTime: Infinity,
      retryOnMount: false,
      refetchOnWindowFocus: false,
      refetchOnReconnect: false,
    }),
};
