import { releasesList, statisticsShow } from '@/shared/api';
import type { ApiClient } from '@/shared/api';

import type { CollectionRepository } from '../model/collection';

/** Collection repository backed by `/api/v1/statistics` and `/api/v1/releases`. */
export function createHttpCollectionRepository(client: ApiClient): CollectionRepository {
  return {
    size: async () => (await statisticsShow({ client, throwOnError: true })).data,
    recentReleases: async (limit) =>
      (await releasesList({ client, throwOnError: true, query: { sort: 'added', limit } })).data
        .items,
  };
}
