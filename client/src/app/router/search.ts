import type { Prefill, ReleaseType } from '@/entities/collection';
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

/** A prefilled job as the API gives it, or nothing. */
export function parsePrefillSearch(raw: Record<string, unknown>): Partial<Prefill> {
  const found = apiSchemas.zJobPrefill.safeParse(raw);
  return found.success ? found.data : { goal: undefined };
}
