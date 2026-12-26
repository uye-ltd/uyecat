import type { CurationKind, MarksOut, OwnIn, OwnOut, SummaryOut } from '@/shared/api';

export type OwnKind = CurationKind;
/** An entry of the catalog the user says something of; `group` is a release as a work. */
export interface Subject {
  readonly kind: OwnKind;
  readonly id: number;
}
/** Everything the user says of one entry. */
export type Own = OwnOut;
export type OwnChange = OwnIn;
/** What lists show of it. */
export type Marks = MarksOut;
export type OwnSummary = SummaryOut;

/** The part of a list search about the user's own data; hidden entries are listed only alone. */
export interface OwnSearch {
  readonly tag: string | undefined;
  readonly favourite: true | undefined;
  readonly hidden: true | undefined;
}

export const MAX_TAG_LENGTH = 50;
export const MAX_NOTE_LENGTH = 10_000;

export function parseOwnSearch(search: Record<string, unknown>): OwnSearch {
  const tag = typeof search['tag'] === 'string' ? search['tag'].trim() : '';
  const set = (value: unknown): true | undefined =>
    value === true || value === 'true' ? true : undefined;
  return {
    tag: tag === '' || tag.length > MAX_TAG_LENGTH ? undefined : tag,
    favourite: set(search['favourite']),
    hidden: set(search['hidden']),
  };
}
