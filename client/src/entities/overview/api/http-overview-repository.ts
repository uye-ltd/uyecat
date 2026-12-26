import { buildRequest, overviewShow } from '@/shared/api';
import type { ApiClient } from '@/shared/api';

import type { OverviewRepository } from '../model/repository';

/** Overview repository backed by `/api/v1/overview`. */
export function createHttpOverviewRepository(client: ApiClient): OverviewRepository {
  return {
    requestBuild: async () => (await buildRequest({ client, throwOnError: true })).data,
    read: async () => (await overviewShow({ client, throwOnError: true })).data,
  };
}
