import { describe, expect, it } from 'vitest';

import { optionWords } from '@/pages/jobs/job/ui/words';

describe('the options of a job in words', () => {
  it('says what was chosen and passes over what was not', () => {
    expect(
      optionWords({
        include_groups: ['album', 'single', 'appears_on'],
        scope: 'primary',
        year_from: 2004,
        year_to: null,
        refetch: false,
        exact: true,
      }),
    ).toEqual([
      'Collects albums, singles and EPs, appearances',
      'Releases of the first artist credited',
      'From 2004',
      'The label name must match exactly',
    ]);
  });

  it('names an option it does not know as it is', () => {
    expect(optionWords({ new_thing: 'a_value', scope: 'all', year_to: 2006 })).toEqual([
      'new thing: "a value"',
      'Releases of every artist credited',
      'Up to 2006',
    ]);
  });
});
