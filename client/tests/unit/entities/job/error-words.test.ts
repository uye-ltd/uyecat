import { describe, expect, it } from 'vitest';

import { errorWords } from '@/entities/job';
import type { ErrorKind } from '@/entities/job';

describe('the words of a failed step', () => {
  it.each<ErrorKind>([
    'unreachable',
    'source_error',
    'quota',
    'login',
    'not_found',
    'playlists_unread',
    'worker_lost',
    'no_progress',
    'earlier_step',
    'unexpected',
  ])('puts %s as a sentence', (kind) => {
    expect(errorWords(kind, 'Spotify')).toMatch(/\.$/);
  });

  it('leaves the rest to the raw text', () => {
    expect(errorWords('other', 'Spotify')).toBeNull();
    expect(errorWords(null, 'Spotify')).toBeNull();
    expect(errorWords(undefined, 'Spotify')).toBeNull();
  });
});
