import type { Overview } from './overview';

/** Port for the overview. */
export interface OverviewRepository {
  read(): Promise<Overview>;
}
