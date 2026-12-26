import {
  buildRequest,
  notificationsSendTest,
  notificationsShow,
  overviewShow,
  reparseRequest,
  reparseShow,
} from '@/shared/api';
import type { ApiClient } from '@/shared/api';

import type { OverviewRepository } from '../model/repository';

/** Overview repository backed by `/api/v1/overview`. */
export function createHttpOverviewRepository(client: ApiClient): OverviewRepository {
  return {
    requestBuild: async () => (await buildRequest({ client, throwOnError: true })).data,
    readReparse: async () => (await reparseShow({ client, throwOnError: true })).data,
    requestReparse: async () => (await reparseRequest({ client, throwOnError: true })).data,
    readNotifications: async () => (await notificationsShow({ client, throwOnError: true })).data,
    sendTestNotification: async () =>
      (await notificationsSendTest({ client, throwOnError: true })).data,
    read: async () => (await overviewShow({ client, throwOnError: true })).data,
  };
}
