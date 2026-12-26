import type { Prefill } from '@/entities/collection';

type SetGoal = 'followed_artists' | 'saved_albums' | 'saved_tracks' | 'own_playlists';

/** The job over a set of the library; nothing is to be chosen for it. */
export const setJob = (goal: SetGoal): Prefill => ({
  goal,
  sources: ['spotify'],
  query: '',
  subjects: {},
});

/** The job that loads everything of one followed artist. */
export const artistJob = (id: string, name: string, url: string): Prefill => ({
  goal: 'artist_releases',
  sources: ['spotify'],
  query: name,
  subjects: { spotify: { key: id, name, url } },
});
