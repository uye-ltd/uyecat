import type { CatalogBuild, Notifications, Overview, Reparse } from './overview';

/** Port for the overview. */
export interface OverviewRepository {
  read(): Promise<Overview>;
  /** Asks a worker to build the catalog, without waiting for its own time. */
  requestBuild(): Promise<CatalogBuild>;
  readReparse(): Promise<Reparse>;
  /** Asks a worker to parse the stored responses again. */
  requestReparse(): Promise<Reparse>;
  readNotifications(): Promise<Notifications>;
  /** Asks the worker to send a test message. */
  sendTestNotification(): Promise<Notifications>;
}
