import type { ReleaseSort, ReleaseType, SourceId } from '@/entities/collection';

/** What the address of the list of releases holds. */
export interface ReleaseSearch {
  readonly q?: string | undefined;
  readonly type?: ReleaseType | undefined;
  readonly source?: SourceId | undefined;
  /** A saved album now, not one now, or one an earlier scan saw and is gone. */
  readonly saved?: 'saved' | 'unsaved' | 'before' | undefined;
  readonly from?: number | undefined;
  readonly to?: number | undefined;
  readonly sort?: ReleaseSort | undefined;
}
