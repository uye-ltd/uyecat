import { PlaybackError, PROBLEMS } from '../model/problems';

const SDK_URL = 'https://sdk.scdn.co/spotify-player.js';

/** How long the SDK may take to load or connect. */
export const SDK_TIMEOUT_MS = 15_000;

/** Track of the Web Playback SDK; a substitute of another market names the original. */
export interface SdkTrack {
  readonly uri: string;
  readonly name: string;
  readonly linked_from?: { readonly uri: string | null };
  readonly artists: readonly { readonly name: string }[];
  readonly album: { readonly images: readonly { readonly url: string }[] };
}

/** State of the Web Playback SDK; times are in milliseconds. */
export interface SdkState {
  readonly context: { readonly uri: string | null };
  readonly paused: boolean;
  readonly position: number;
  readonly duration: number;
  readonly track_window: { readonly current_track: SdkTrack | null };
}

/** Events of the Web Playback SDK and what they carry. */
export interface SdkEvents {
  readonly ready: { readonly device_id: string };
  readonly not_ready: { readonly device_id: string };
  readonly player_state_changed: SdkState | null;
  readonly autoplay_failed: unknown;
  readonly initialization_error: unknown;
  readonly authentication_error: unknown;
  readonly account_error: unknown;
  readonly playback_error: { readonly message: string };
}

/** Player of the Web Playback SDK, limited to what is used. */
export interface SdkPlayer {
  addListener<Event extends keyof SdkEvents>(
    event: Event,
    listener: (value: SdkEvents[Event]) => void,
  ): unknown;
  connect(): Promise<boolean>;
  disconnect(): void;
  getCurrentState(): Promise<SdkState | null>;
  pause(): Promise<void>;
  resume(): Promise<void>;
  seek(milliseconds: number): Promise<void>;
  nextTrack(): Promise<void>;
  previousTrack(): Promise<void>;
  setVolume(volume: number): Promise<void>;
  activateElement(): Promise<void>;
}

/** Global of the Web Playback SDK. */
export interface SpotifySdk {
  readonly Player: new (options: {
    readonly name: string;
    readonly volume: number;
    readonly getOAuthToken: (callback: (token: string) => void) => void;
  }) => SdkPlayer;
}

declare global {
  interface Window {
    Spotify?: SpotifySdk;
    onSpotifyWebPlaybackSDKReady?: () => void;
  }
}

let loading: Promise<SpotifySdk> | null = null;

function load(): Promise<SpotifySdk> {
  const script = document.createElement('script');
  return new Promise<SpotifySdk>((resolve, reject) => {
    const fail = (): void => {
      script.remove();
      reject(new PlaybackError(PROBLEMS.sdk));
    };
    const timer = setTimeout(fail, SDK_TIMEOUT_MS);
    window.onSpotifyWebPlaybackSDKReady = () => {
      clearTimeout(timer);
      if (window.Spotify === undefined) {
        fail();
      } else {
        resolve(window.Spotify);
      }
    };
    script.onerror = fail;
    script.src = SDK_URL;
    document.body.append(script);
  });
}

/** Loads the Web Playback SDK once, when something is first played; a failed load can be retried. */
export async function loadSpotifySdk(): Promise<SpotifySdk> {
  if (window.Spotify !== undefined) {
    return window.Spotify;
  }
  loading ??= load().finally(() => {
    loading = null;
  });
  return loading;
}
