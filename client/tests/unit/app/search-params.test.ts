import { describe, expect, it } from 'vitest';

import {
  parseArtistSearch,
  parsePrefillSearch,
  parseQuerySearch,
  parseRecordSearch,
} from '@/app/router/search';

describe('what addresses hold', () => {
  it('keeps what makes sense and leaves out the rest', () => {
    expect(parseRecordSearch({ key: 'spotify:1', other: 'x' })).toEqual({ key: 'spotify:1' });
    expect(parseRecordSearch({ key: '' })).toEqual({});
    expect(parseArtistSearch({ type: 'ep' })).toEqual({ type: 'ep' });
    expect(parseArtistSearch({ type: 'tape' })).toEqual({});
    expect(parseQuerySearch({ q: 1984 })).toEqual({ q: '1984' });
    expect(parseQuerySearch({})).toEqual({});
    expect(parsePrefillSearch({ goal: 'nothing' })).toEqual({});
  });
});
