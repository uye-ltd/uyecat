import { describe, expect, it } from 'vitest';

import { formatBytes, formatCount, formatDuration, formatMoment } from '@/shared/lib/time/format';

const NOW = new Date(2026, 11, 26, 12, 0);
const at = (year: number, month: number, day: number) =>
  new Date(year, month, day, 9, 5).toISOString();

describe('formatMoment', () => {
  it.each([
    [at(2026, 11, 26), 'today 09:05'],
    [at(2026, 11, 25), 'yesterday 09:05'],
    [at(2026, 11, 27), 'tomorrow 09:05'],
    [at(2026, 11, 3), '3 December 09:05'],
    [at(2025, 11, 3), '3 December 2025 09:05'],
  ])('writes %s as %s', (iso, expected) => {
    expect(formatMoment(iso, NOW)).toBe(expected);
  });
});

describe('formatCount', () => {
  it('separates thousands', () => {
    expect(formatCount(127_412)).toBe('127,412');
  });
});

describe('lengths and sizes', () => {
  it.each([
    [5, 'under a minute'],
    [61, '2 min'],
    [7200, '2 h'],
    [86_400, '1 day'],
    [200_000, '3 days'],
  ])('writes %i seconds as %s', (seconds, text) => {
    expect(formatDuration(seconds)).toBe(text);
  });

  it.each([
    [512, '512 B'],
    [11_400_000_000, '11.4 GB'],
    [250_000_000, '250 MB'],
  ])('writes %i bytes as %s', (bytes, text) => {
    expect(formatBytes(bytes)).toBe(text);
  });
});
