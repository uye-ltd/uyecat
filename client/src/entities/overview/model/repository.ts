import type { CatalogBuild, Overview } from './overview';

/** Port for the overview. */
export interface OverviewRepository {
  read(): Promise<Overview>;
  /** Asks a worker to build the catalog, without waiting for its own time. */
  requestBuild(): Promise<CatalogBuild>;
}
