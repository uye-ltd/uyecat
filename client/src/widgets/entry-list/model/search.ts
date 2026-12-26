import type { EntryKind, EntryQuery, EntrySort, SourceId } from '@/entities/collection';
import { parseOwnSearch } from '@/entities/curation';

/** What the address of a list holds: its search, filters and order. */
export type EntrySearch = Omit<EntryQuery, 'sort'> & { readonly sort?: EntrySort | undefined };

export const SOURCES: readonly SourceId[] = ['spotify', 'discogs', 'bandcamp'];
export const SORTS: readonly EntrySort[] = ['name', 'releases', 'added'];
const COLLECTED = ['all', 'some', 'none'] as const;
const LIBRARY = ['saved', 'followed', 'former'] as const;

const oneOf = <Value extends string>(values: readonly Value[], found: unknown): Value | undefined =>
  values.find((value) => value === found);

/** The relations to the library a list can be filtered by; a label is not followed. */
export const libraryChoices = (kind: EntryKind) =>
  kind === 'artist' ? LIBRARY : LIBRARY.filter((value) => value !== 'followed');

/**
 * Reads the address of a list. Every key is given, if only as undefined: the router lays the
 * result over what the address says, and what makes no sense must not show through.
 */
export function parseEntrySearch(kind: EntryKind, raw: Record<string, unknown>): EntrySearch {
  const q = typeof raw['q'] === 'string' || typeof raw['q'] === 'number' ? String(raw['q']) : '';
  return {
    ...parseOwnSearch(raw),
    q: q === '' ? undefined : q.slice(0, 200),
    source: oneOf(SOURCES, raw['source']),
    library: oneOf(libraryChoices(kind), raw['library']),
    collected: oneOf(COLLECTED, raw['collected']),
    sort: oneOf(SORTS, raw['sort']),
  };
}
