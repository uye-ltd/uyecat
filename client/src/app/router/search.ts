import type { Prefill, ReleaseType, TrackQuery } from '@/entities/collection';
import { parseOwnSearch } from '@/entities/curation';
import { MATCH_KINDS } from '@/entities/match';
import type { MatchKind } from '@/entities/match';
import type { ReleaseSearch } from '@/pages/collection/releases';
import type { LibraryView } from '@/pages/library';
import { apiSchemas } from '@/shared/api';

// What the addresses hold besides their path, read so that a hand-written one cannot break a page.

const TYPES: readonly ReleaseType[] = ['album', 'ep', 'single', 'compilation', 'unknown'];

const text = (value: unknown): string | undefined =>
  typeof value === 'string' && value !== '' ? value : undefined;

// Every parser gives all its keys, if only as undefined: the router lays the result over what the
// address says, and what makes no sense must not show through.

export function parseRecordSearch(raw: Record<string, unknown>): { key?: string | undefined } {
  return { key: text(raw['key']) };
}

export function parseArtistSearch(raw: Record<string, unknown>): {
  key?: string | undefined;
  type?: ReleaseType | undefined;
} {
  return { ...parseRecordSearch(raw), type: TYPES.find((found) => found === raw['type']) };
}

export function parseQuerySearch(raw: Record<string, unknown>): { q?: string | undefined } {
  // The router reads a number as a number.
  const q = typeof raw['q'] === 'number' ? String(raw['q']) : text(raw['q']);
  return { q: q?.slice(0, 200) };
}

export function parseTracksSearch(raw: Record<string, unknown>): TrackQuery {
  return { ...parseQuerySearch(raw), ...parseOwnSearch(raw) };
}

/** A prefilled job as the API gives it, or nothing. */
export function parsePrefillSearch(raw: Record<string, unknown>): Partial<Prefill> {
  const found = apiSchemas.zJobPrefill.safeParse(raw);
  return found.success ? found.data : { goal: undefined };
}

const oneOf = <Value extends string>(values: readonly Value[], found: unknown): Value | undefined =>
  values.find((value) => value === found);

const year = (value: unknown): number | undefined =>
  typeof value === 'number' && Number.isInteger(value) && value >= 1000 && value <= 2999
    ? value
    : undefined;

export function parseReleaseSearch(raw: Record<string, unknown>): ReleaseSearch {
  return {
    ...parseQuerySearch(raw),
    ...parseOwnSearch(raw),
    type: oneOf(TYPES, raw['type']),
    source: oneOf(['spotify', 'discogs', 'bandcamp'] as const, raw['source']),
    saved: oneOf(['saved', 'unsaved', 'before'] as const, raw['saved']),
    from: year(raw['from']),
    to: year(raw['to']),
    sort: oneOf(['name', 'added', 'year'] as const, raw['sort']),
  };
}

export function parseLibrarySearch(raw: Record<string, unknown>): {
  view?: LibraryView | undefined;
} {
  return { view: oneOf(['artists', 'albums', 'tracks', 'playlists'] as const, raw['view']) };
}

export function parseMatchSearch(raw: Record<string, unknown>): { kind?: MatchKind | undefined } {
  return { kind: oneOf(MATCH_KINDS, raw['kind']) };
}
