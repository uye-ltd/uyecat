import type { Own, OwnChange, OwnSummary, Subject } from './curation';

/** Port for the user's own data. Every change answers with what the entry has after it. */
export interface CurationRepository {
  summary(): Promise<OwnSummary>;
  show(subject: Subject): Promise<Own>;
  change(subject: Subject, change: OwnChange): Promise<Own>;
  addTag(subject: Subject, tag: string): Promise<Own>;
  removeTag(subject: Subject, tag: string): Promise<Own>;
}
