import { describe, expect, it } from 'vitest';

import { buildWords } from '@/features/unlink-record/model/build-words';
import { createStatistics } from '@/shared/mocks/collection-data';

const outcome = (build: Partial<ReturnType<typeof createStatistics>['build']>) => ({
  kind: 'release' as const,
  first: 'discogs:1',
  second: 'spotify:a',
  decision: 'reject' as const,
  change: 'recorded' as const,
  build: { ...createStatistics().build, ...build },
});

describe('when a decision shows in the catalog', () => {
  it.each([
    [{ running_since: '2026-01-01T00:00:00Z' }, /A build is running now/],
    [{ due: false }, /up to date/],
    [{ due: true }, /^A catalog build is due\.$/],
    [{ due: true, next_at: '2026-01-01T00:00:00Z' }, /not before/],
  ])('%o', (build, words) => {
    expect(buildWords(outcome(build))).toMatch(words);
  });
});
