import type { SpotifyReturn } from './spotify';

/** The page of the client Spotify sends the browser back to. */
export const SPOTIFY_CALLBACK_PATH = '/spotify/callback';

/**
 * Takes code and state out of the address of the callback page, and out of the history, before
 * anything else can see them. Null on any other address, or without a state.
 */
export function takeSpotifyReturn({
  location,
  history,
}: {
  readonly location: Pick<Location, 'pathname' | 'search'>;
  readonly history: Pick<History, 'replaceState' | 'state'>;
}): SpotifyReturn | null {
  if (location.pathname !== SPOTIFY_CALLBACK_PATH || location.search === '') {
    return null;
  }
  const query = new URLSearchParams(location.search);
  history.replaceState(history.state, '', SPOTIFY_CALLBACK_PATH);
  const state = query.get('state');
  return state === null ? null : { state, code: query.get('code'), error: query.get('error') };
}
