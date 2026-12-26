import { describe, expect, it } from 'vitest';

import {
  EMPTY_DRAFT,
  includedSources,
  optionRows,
  relationOptions,
  specOf,
  toRequest,
  whatOf,
  whatOptions,
  withGoal,
  withWhat,
} from '@/features/create-job/model/sentence';
import type { Draft, What } from '@/features/create-job/model/sentence';
import { GOALS } from '@/shared/mocks/goals-data';

const spec = (draft: Draft) => {
  const found = specOf(GOALS, draft.goal);
  if (found === undefined) {
    throw new Error(draft.goal);
  }
  return found;
};

const words = (draft: Draft): string => {
  const what = whatOf(draft);
  const first = whatOptions(what).find(({ value }) => value === what)?.label;
  const second = relationOptions(what, GOALS).find(({ value }) => value === draft.goal)?.label;
  return `${String(first)} ${String(second)}`;
};

describe('the job sentence', () => {
  it.each<[What, string]>([
    ['releases', 'All releases by artist'],
    ['albums', 'All albums by artist'],
    ['singles', 'All singles and EPs by artist'],
    ['everything', 'Everything featuring artist'],
    ['artists', 'All artists I follow'],
    ['one', 'One release at the Bandcamp address'],
  ])('reads %s', (what, sentence) => {
    expect(words(withWhat(EMPTY_DRAFT, what, GOALS))).toBe(sentence);
  });

  it('reads every relation of every first word', () => {
    for (const { value: what } of whatOptions('releases')) {
      const start = withWhat(EMPTY_DRAFT, what, GOALS);
      for (const { value: goal } of relationOptions(what, GOALS)) {
        const moved = withGoal(start, spec({ ...start, goal }), spec(start));
        expect(whatOf(moved)).toBe(what === 'albums' || what === 'singles' ? 'releases' : what);
        expect(moved.sources.length).toBeGreaterThan(0);
      }
    }
  });

  it('calls a choice of release groups by what it is', () => {
    const chosen = { ...EMPTY_DRAFT, options: { include_groups: ['album', 'appears_on'] } };

    expect(whatOf(chosen)).toBe('chosen');
    expect(whatOptions('chosen').map(({ label }) => label)).toContain('Chosen releases');
    expect(whatOptions('releases').map(({ label }) => label)).not.toContain('Chosen releases');
  });

  it('keeps the name while the subject is of the same kind', () => {
    const typed = { ...EMPTY_DRAFT, query: 'Glass Orchard' };

    expect(withWhat(typed, 'everything', GOALS).query).toBe('Glass Orchard');
    expect(withWhat(typed, 'artists', GOALS).query).toBe('');
  });

  it('lists each option of the chosen sources once, as far as the depth has it', () => {
    const names = (draft: Draft) => optionRows(draft, spec(draft)).map((row) => row.option.name);
    const listed = withWhat(EMPTY_DRAFT, 'artists', GOALS);

    expect(names(EMPTY_DRAFT)).toEqual(['include_groups', 'full_tracks', 'refetch']);
    expect(names({ ...EMPTY_DRAFT, sources: ['discogs'] })).toEqual(['refetch']);
    expect(names(listed)).toEqual(['refetch']);
  });

  it('leaves out a source with nobody chosen and the options of other sources', () => {
    const subject = {
      key: '101',
      name: 'Glass Orchard',
      url: '',
      detail: '',
      image_url: '',
      followers: null,
      genres: [],
    };
    const draft = { ...EMPTY_DRAFT, query: ' Glass ', options: { full_tracks: false } };

    expect(includedSources(draft, spec(draft), { discogs: subject })).toEqual(['discogs']);
    expect(toRequest(draft, spec(draft), { discogs: subject })).toEqual({
      goal: 'artist_releases',
      sources: ['discogs'],
      query: 'Glass',
      subjects: { discogs: { key: '101', name: 'Glass Orchard', url: '' } },
      depth: null,
      options: { discogs: {} },
    });
  });
});
