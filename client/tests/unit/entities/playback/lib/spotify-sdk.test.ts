import { afterEach, describe, expect, it, vi } from 'vitest';

import { createPlayer } from '@/entities/playback';

const script = () => document.querySelector<HTMLScriptElement>('script[src*="sdk.scdn.co"]');
const token = () =>
  Promise.resolve({
    access_token: 't',
    expires_at: new Date(Date.now() + 3_600_000).toISOString(),
  });

afterEach(() => {
  script()?.remove();
  delete window.Spotify;
});

describe('the Web Playback SDK', () => {
  it('is loaded at the first play only, and a failed load is told', async () => {
    const player = createPlayer({ token });
    // Keeps the test environment from fetching it.
    const append = vi.spyOn(document.body, 'append').mockImplementation(() => undefined);
    expect(append).not.toHaveBeenCalled();

    player.play({ context: 'spotify:album:a', page: '/' });
    await vi.waitFor(() => {
      expect(append).toHaveBeenCalledOnce();
    });
    const added = append.mock.calls[0]?.[0] as HTMLScriptElement;
    expect(added.src).toBe('https://sdk.scdn.co/spotify-player.js');
    added.onerror?.(new Event('error'));

    await vi.waitFor(() => {
      expect(player.getState().problem?.message).toMatch(/did not load/);
    });
  });

  it.each([
    ['gives the player once it is ready', true, null],
    ['says when it came without a player', false, /did not load/],
  ])('%s', async (_, present, words) => {
    const player = createPlayer({ token });
    const append = vi.spyOn(document.body, 'append').mockImplementation(() => undefined);
    player.play({ context: 'spotify:album:a', page: '/' });
    await vi.waitFor(() => {
      expect(append).toHaveBeenCalledOnce();
    });
    const connect = vi.fn(() => Promise.resolve(false));
    if (present) {
      window.Spotify = {
        Player: class {
          addListener = vi.fn();
          connect = connect;
          disconnect = vi.fn();
          activateElement = () => Promise.resolve();
        },
      } as unknown as NonNullable<typeof window.Spotify>;
    }

    window.onSpotifyWebPlaybackSDKReady?.();

    await vi.waitFor(() => {
      expect(player.getState().problem?.message).toMatch(words ?? /did not start/);
    });
  });
});
