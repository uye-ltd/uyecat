import { describe, expect, it } from 'vitest';

import { counterLabel, currentSteps, jobTitle, progressText, stepStatus } from '@/entities/job';
import type { StepLike } from '@/entities/job';

const STEP: StepLike = {
  source: 'spotify',
  state: 'queued',
  unit: 'releases',
  done: 0,
  total: null,
  wait_reason: null,
  not_before: null,
  stop_request: null,
};

describe('the words of a job', () => {
  it.each([
    ['artist_releases', null, 'All releases by artist Prince'],
    ['artist_appearances', null, 'Everything featuring Prince'],
    ['label_releases', null, 'All releases on the label Prince'],
    ['followed_artists', 'listed', 'All artists I follow'],
    ['own_playlists', 'releases', 'All releases by the artists in my own playlists'],
    ['saved_albums', 'listed', 'All artists on my saved albums'],
    ['saved_tracks', 'releases', 'All releases by the artists on my saved tracks'],
    ['playlist', 'listed', 'All artists in the playlist Prince'],
    ['bandcamp_account', null, 'Everything on the Bandcamp page Prince'],
    ['bandcamp_release', null, 'One Bandcamp release: Prince'],
  ] as const)('names a job of %s', (goal, depth, title) => {
    expect(jobTitle({ goal, depth, name: 'Prince' })).toBe(title);
  });

  it('says what a step waits for and what is asked of it', () => {
    const later = new Date(Date.now() + 3_600_000).toISOString();
    const waiting = { ...STEP, state: 'waiting', not_before: later } as const;

    expect(stepStatus({ ...waiting, wait_reason: 'quota' }).text).toMatch(/quota, continues/);
    expect(stepStatus({ ...waiting, wait_reason: 'retry' }).text).toMatch(/tries again/);
    expect(stepStatus({ ...waiting, wait_reason: 'daily_ceiling' }).text).toMatch(/ceiling/);
    expect(stepStatus(waiting).text).toBe('Waiting');
    expect(stepStatus({ ...STEP, stop_request: 'pause' }).text).toBe(
      'Pausing at the next safe point',
    );
  });

  it('counts only what is known', () => {
    expect(progressText(STEP)).toBe('No count yet');
    expect(progressText({ ...STEP, done: 1200 })).toBe('1,200 releases');
    expect(progressText({ ...STEP, done: 3, total: 9 })).toBe('3 of 9 releases');
  });

  it('takes of each source the step that counts now', () => {
    const steps: StepLike[] = [
      { ...STEP, state: 'succeeded' },
      { ...STEP, state: 'running' },
      { ...STEP, state: 'queued' },
    ];

    expect(currentSteps(steps)).toEqual([steps[1]]);
  });

  it('labels counters it knows and reads out the others', () => {
    expect(counterLabel('releases_fetched')).toBe('Releases stored');
    expect(counterLabel('version_pages')).toBe('Version pages');
  });
});
