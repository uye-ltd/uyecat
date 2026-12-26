import { describe, expect, it, vi } from 'vitest';

import { takeSpotifyReturn } from '@/entities/spotify';

function opened(pathname: string, search: string) {
  const replaceState = vi.fn<History['replaceState']>();
  const found = takeSpotifyReturn({
    location: { pathname, search },
    history: { replaceState, state: null },
  });
  return { found, replaceState };
}

describe('what Spotify sends back', () => {
  it('is taken out of the address and the history', () => {
    const { found, replaceState } = opened('/spotify/callback', '?code=c&state=s');

    expect(found).toEqual({ state: 's', code: 'c', error: null });
    expect(replaceState).toHaveBeenCalledWith(null, '', '/spotify/callback');
  });

  it('is removed also when it has no state to finish', () => {
    const { found, replaceState } = opened('/spotify/callback', '?code=c');

    expect(found).toBeNull();
    expect(replaceState).toHaveBeenCalledOnce();
  });

  it.each([
    ['/settings', '?code=c&state=s'],
    ['/spotify/callback', ''],
  ])('is nothing at %s%s', (path, search) => {
    const { found, replaceState } = opened(path, search);

    expect(found).toBeNull();
    expect(replaceState).not.toHaveBeenCalled();
  });
});
