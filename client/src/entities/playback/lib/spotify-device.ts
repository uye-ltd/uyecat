import { LOGIN_REJECTED, PlaybackError, problemOf, PROBLEMS } from '../model/problems';
import type { PlayerProblem } from '../model/problems';

import { SDK_TIMEOUT_MS } from './spotify-sdk';
import type { SdkPlayer, SdkState, SpotifySdk } from './spotify-sdk';
import type { TokenCache } from './token-cache';

/** The SDK reports this when a pause finds nothing to pause. */
const NOTHING_LOADED = /no list was loaded/i;

/** This browser as a Spotify device. */
export interface SpotifyDevice {
  readonly player: SdkPlayer;
  /** Resolves to the device id. */
  readonly ready: Promise<string>;
  readonly close: () => void;
}

export interface DeviceEvents {
  readonly onState: (state: SdkState | null) => void;
  readonly onBlocked: () => void;
  /** The track failed; the device is still usable. */
  readonly onTrackError: () => void;
  /** The device is no longer usable. */
  readonly onLost: (problem: PlayerProblem) => void;
}

/** Connects this browser to Spotify as a device. */
export function connectSpotifyDevice(
  sdk: SpotifySdk,
  tokens: TokenCache,
  volume: number,
  events: DeviceEvents,
): SpotifyDevice {
  const { promise: ready, resolve, reject } = Promise.withResolvers<string>();
  // A device closed while nobody waits for it is not an unhandled failure.
  ready.catch(() => undefined);
  let closed = false;
  let tokenProblem: PlayerProblem | null = null;

  const player = new sdk.Player({
    name: 'uyecat',
    volume,
    getOAuthToken: (callback) => {
      tokens.get().then(callback, (error: unknown) => {
        tokenProblem = problemOf(error);
        callback('');
      });
    },
  });
  const close = (): void => {
    if (closed) {
      return;
    }
    closed = true;
    clearTimeout(timer);
    reject(new PlaybackError(PROBLEMS.lost));
    player.disconnect();
  };
  const lose = (message: string, settings = false): void => {
    if (!closed) {
      reject(new PlaybackError(message, settings));
      close();
      events.onLost({ message, settings });
    }
  };
  const timer = setTimeout(() => {
    lose(PROBLEMS.noDevice);
  }, SDK_TIMEOUT_MS);
  const listen: SdkPlayer['addListener'] = (event, listener) =>
    player.addListener(event, (value) => {
      if (!closed) {
        listener(value);
      }
    });

  listen('ready', ({ device_id }) => {
    clearTimeout(timer);
    resolve(device_id);
  });
  listen('not_ready', () => {
    lose(PROBLEMS.lost);
  });
  listen('initialization_error', () => {
    lose(PROBLEMS.unsupported);
  });
  listen('account_error', () => {
    lose(PROBLEMS.premium);
  });
  listen('authentication_error', () => {
    tokens.clear();
    lose(tokenProblem?.message ?? LOGIN_REJECTED, tokenProblem?.settings ?? true);
  });
  listen('autoplay_failed', () => {
    events.onBlocked();
  });
  listen('playback_error', ({ message }) => {
    if (!NOTHING_LOADED.test(message)) {
      events.onTrackError();
    }
  });
  listen('player_state_changed', (state) => {
    events.onState(state);
  });
  player.connect().then(
    (connected) => {
      if (!connected) {
        lose(PROBLEMS.noDevice);
      }
    },
    () => {
      lose(PROBLEMS.noDevice);
    },
  );
  return { player, ready, close };
}
