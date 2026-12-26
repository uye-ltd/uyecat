import type { ReleaseOut, StatisticsOut } from '@/shared/api';

/** The size of what is collected, and of the database that holds it. */
export type CollectionSize = StatisticsOut;
/** An album as a work, as the catalog lists it. */
export type Release = ReleaseOut;

/** Port for the collection. */
export interface CollectionRepository {
  size(): Promise<CollectionSize>;
  recentReleases(limit: number): Promise<Release[]>;
}
