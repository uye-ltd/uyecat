interface FakeBody {
  readonly context_uri?: string | undefined;
  readonly uris?: readonly string[] | undefined;
  readonly offset?: { readonly uri: string } | undefined;
}

/** The player of the SDK as the mocks stand in for it, with what drives it from outside. */
export interface FakeSpotify {
  play(body: FakeBody): void;
  emit(event: string, value: unknown): void;
  /** What was asked of the player, such as `pause` or `seek:30000`. */
  readonly calls: string[];
}

declare global {
  interface Window {
    fakeSpotify?: FakeSpotify;
  }
}

/**
 * Puts a stand-in for the Web Playback SDK on the page. The mock worker serves its source as the
 * script of the SDK, so it uses nothing from outside its own body.
 */
export function installFakeSpotify(): void {
  const listeners = new Map<string, (value: unknown) => void>();
  const calls: string[] = [];
  let tracks: string[] = [];
  let context: string | null = null;
  let index = 0;
  let paused = true;
  let position = 0;
  const emit = (event: string, value: unknown): void => {
    listeners.get(event)?.(value);
  };
  const stateNow = () => ({
    context: { uri: context },
    paused,
    position,
    duration: 200_000,
    track_window: {
      current_track: {
        uri: tracks[index] ?? '',
        name: `Demo track ${String(index + 1)}`,
        artists: [{ name: 'Demo Artist' }],
        album: { images: [] },
      },
    },
  });
  const changed = (call: string): Promise<void> => {
    calls.push(call);
    emit('player_state_changed', stateNow());
    return Promise.resolve();
  };
  class Player {
    addListener(event: string, listener: (value: unknown) => void): void {
      listeners.set(event, listener);
    }
    connect(): Promise<boolean> {
      calls.push('connect');
      setTimeout(() => {
        emit('ready', { device_id: 'fake-device' });
      });
      return Promise.resolve(true);
    }
    disconnect(): void {
      calls.push('disconnect');
    }
    getCurrentState() {
      return Promise.resolve(tracks.length === 0 ? null : stateNow());
    }
    pause(): Promise<void> {
      paused = true;
      return changed('pause');
    }
    resume(): Promise<void> {
      paused = false;
      return changed('resume');
    }
    seek(milliseconds: number): Promise<void> {
      position = milliseconds;
      return changed(`seek:${String(milliseconds)}`);
    }
    nextTrack(): Promise<void> {
      index = Math.min(index + 1, tracks.length - 1);
      position = 0;
      return changed('next');
    }
    previousTrack(): Promise<void> {
      index = Math.max(index - 1, 0);
      position = 0;
      return changed('previous');
    }
    setVolume(volume: number): Promise<void> {
      calls.push(`volume:${String(volume)}`);
      return Promise.resolve();
    }
    activateElement(): Promise<void> {
      return Promise.resolve();
    }
  }
  window.fakeSpotify = {
    calls,
    emit,
    play: ({ context_uri, uris, offset }) => {
      context = context_uri ?? null;
      const first = offset?.uri ?? 'spotify:track:fake1';
      tracks = uris === undefined ? [first, 'spotify:track:fake2'] : [...uris];
      index = Math.max(0, tracks.indexOf(offset?.uri ?? ''));
      paused = false;
      position = 0;
      setTimeout(() => {
        emit('player_state_changed', stateNow());
      });
    },
  };
  window.Spotify = { Player } as unknown as typeof window.Spotify;
  window.onSpotifyWebPlaybackSDKReady?.();
}
