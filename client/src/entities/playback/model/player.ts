import { connectSpotifyDevice } from '../lib/spotify-device';
import type { SpotifyDevice } from '../lib/spotify-device';
import { loadSpotifySdk } from '../lib/spotify-sdk';
import type { SdkState, SdkTrack, SpotifySdk } from '../lib/spotify-sdk';
import { startPlayback } from '../lib/spotify-web-api';
import type { PlayBody } from '../lib/spotify-web-api';
import { createTokenCache } from '../lib/token-cache';

import { PlaybackError, problemOf, PROBLEMS } from './problems';
import type { PlayerProblem } from './problems';
import type { PlayerTokenRepository } from './repository';

export type { PlayerProblem };

/** What to play, and where its tracks have pages here. */
export interface PlayRequest {
  /** URI of an album, playlist or artist; or `uris`. */
  readonly context?: string | undefined;
  /** Tracks to play in this order. */
  readonly uris?: readonly string[] | undefined;
  /** The track to start at. */
  readonly offset?: string | undefined;
  /** The page it is played from. */
  readonly page: string;
  /** Pages of tracks by their URIs. */
  readonly trackPages?: Readonly<Record<string, string>> | undefined;
}

export interface NowPlaying {
  readonly uri: string;
  readonly title: string;
  readonly artists: string;
  readonly cover: string | null;
  /** The page of the track here, or of what it is played from. */
  readonly page: string;
}

export interface PlayerState {
  readonly status: 'idle' | 'starting' | 'playing' | 'paused';
  /** What was asked for last; null until something is. */
  readonly request: PlayRequest | null;
  readonly track: NowPlaying | null;
  /** Seconds into the track at the moment `at`. */
  readonly position: number;
  /** Milliseconds since the epoch. */
  readonly at: number;
  /** Seconds; 0 when unknown. */
  readonly duration: number;
  /** From 0 to 1. */
  readonly volume: number;
  readonly problem: PlayerProblem | null;
}

export interface Player {
  readonly getState: () => PlayerState;
  readonly subscribe: (listener: () => void) => () => void;
  /** Call in the click that asks for it, so that the browser lets the music start. */
  readonly play: (request: PlayRequest) => void;
  /** Pauses or goes on; after a problem tries again. */
  readonly toggle: () => void;
  readonly next: () => void;
  readonly previous: () => void;
  readonly seek: (seconds: number) => void;
  readonly setVolume: (volume: number) => void;
  /** Stops, leaves Spotify's list of devices and forgets the token. */
  readonly reset: () => void;
}

/** How long Spotify may take to play after it accepted the start. */
const START_TIMEOUT_MS = 10_000;
const VOLUME_KEY = 'uyecat.volume';

/** Seconds into the track at the moment `now`. */
export function positionAt({ status, position, at, duration }: PlayerState, now: number): number {
  const passed = status === 'playing' ? Math.max(0, now - at) / 1000 : 0;
  return Math.min(position + passed, duration > 0 ? duration : Number.POSITIVE_INFINITY);
}

/** The page at Spotify of what a request asks for. */
export function spotifyPage({ context, uris, offset }: PlayRequest): string {
  const [, kind, id] = (offset ?? context ?? uris?.[0] ?? '').split(':');
  return kind === undefined || id === undefined
    ? 'https://open.spotify.com/'
    : `https://open.spotify.com/${kind}/${id}`;
}

function bodyOf({ context, uris, offset }: PlayRequest): PlayBody {
  return {
    ...(context === undefined ? { uris: uris ?? [] } : { context_uri: context }),
    // Spotify takes no start within an artist.
    ...(offset === undefined || context?.startsWith('spotify:artist:') === true
      ? {}
      : { offset: { uri: offset } }),
  };
}

const urisOf = (track: SdkTrack) =>
  [track.uri, track.linked_from?.uri].filter((uri): uri is string => typeof uri === 'string');

/** Whether a state is of what was asked for, and not left over from before. */
function isOf({ context, uris, offset }: PlayRequest, state: SdkState): boolean {
  const played = state.track_window.current_track;
  if (context !== undefined && state.context.uri === context) {
    return true;
  }
  return played !== null && urisOf(played).some((uri) => uri === offset || uris?.includes(uri));
}

function nowPlaying(track: SdkTrack, request: PlayRequest): NowPlaying {
  const page = urisOf(track)
    .map((uri) => request.trackPages?.[uri])
    .find((found) => found !== undefined);
  return {
    uri: track.linked_from?.uri ?? track.uri,
    title: track.name,
    artists: track.artists.map(({ name }) => name).join(', '),
    cover: track.album.images[0]?.url ?? null,
    page: page ?? request.page,
  };
}

function storedVolume(): number {
  const stored = Number(localStorage.getItem(VOLUME_KEY) ?? '1');
  return stored >= 0 && stored <= 1 ? stored : 1;
}

const IDLE = {
  status: 'idle',
  request: null,
  track: null,
  position: 0,
  at: 0,
  duration: 0,
  problem: null,
} as const;

/** The player of this browser. It touches Spotify only once something is played. */
export function createPlayer(
  repository: PlayerTokenRepository,
  loadSdk: () => Promise<SpotifySdk> = loadSpotifySdk,
): Player {
  const tokens = createTokenCache(repository);
  const listeners = new Set<() => void>();
  let state: PlayerState = { ...IDLE, volume: storedVolume() };
  let device: SpotifyDevice | null = null;
  // Every start and stop takes a new number; a start that lost its number keeps quiet.
  let generation = 0;
  let timer: ReturnType<typeof setTimeout> | undefined;

  const set = (changes: Partial<PlayerState>): void => {
    state = { ...state, ...changes };
    for (const listener of listeners) {
      listener();
    }
  };
  const stop = (problem: PlayerProblem | null): void => {
    generation += 1;
    clearTimeout(timer);
    set({ status: 'idle', problem });
  };
  const failWith = (message: string): void => {
    stop({ message, settings: false });
  };
  /** Runs a command of the SDK player, which may be gone or refuse. */
  const command = (run: (opened: SpotifyDevice) => Promise<void>): void => {
    if (device !== null) {
      run(device).catch(() => {
        failWith(PROBLEMS.lost);
      });
    }
  };

  const show = (request: PlayRequest, found: SdkState): void => {
    const track = found.track_window.current_track;
    clearTimeout(timer);
    set({
      status: found.paused ? 'paused' : 'playing',
      track: track === null ? state.track : nowPlaying(track, request),
      position: found.position / 1000,
      at: Date.now(),
      duration: found.duration / 1000,
      problem: found.paused ? state.problem : null,
    });
  };

  const onState = (found: SdkState | null): void => {
    const { status, request } = state;
    if (request === null || status === 'idle') {
      return;
    }
    if (found === null) {
      if (status !== 'starting') {
        failWith(PROBLEMS.moved);
      }
    } else if (status !== 'starting' || (!found.paused && isOf(request, found))) {
      show(request, found);
    }
  };

  const connect = (sdk: SpotifySdk): SpotifyDevice => {
    const opened: SpotifyDevice = connectSpotifyDevice(sdk, tokens, state.volume, {
      onState,
      onBlocked: () => {
        clearTimeout(timer);
        set({ status: 'paused', problem: { message: PROBLEMS.blocked, settings: false } });
      },
      onTrackError: () => {
        // Spotify may go on with the next track, which the bar would not follow.
        command(({ player }) => player.pause());
        failWith(PROBLEMS.track);
      },
      onLost: (problem) => {
        if (device === opened) {
          device = null;
          stop(problem);
        }
      },
    });
    return opened;
  };

  /** Waits for the music after Spotify accepted the start; its events usually come first. */
  const expect = (request: PlayRequest, opened: SpotifyDevice): void => {
    const mine = generation;
    timer = setTimeout(() => {
      void opened.player
        .getCurrentState()
        .catch(() => null)
        .then((found) => {
          if (mine !== generation || state.status !== 'starting') {
            return;
          }
          if (found !== null && !found.paused) {
            show(request, found);
          } else {
            failWith(PROBLEMS.notStarted);
          }
        });
    }, START_TIMEOUT_MS);
  };

  const start = async (request: PlayRequest, mine: number): Promise<void> => {
    const wanted = (): boolean => mine === generation;
    // The token first: without a login nothing else is worth loading.
    await tokens.get();
    if (!wanted()) return;
    const sdk = await loadSdk();
    if (!wanted()) return;
    device ??= connect(sdk);
    const opened = device;
    opened.player.activateElement().catch(() => undefined);
    const deviceId = await opened.ready;
    await startPlayback(tokens, deviceId, bodyOf(request), wanted);
    if (wanted()) {
      if (state.status === 'starting') expect(request, opened);
    } else if (state.status === 'idle') {
      // Stopped while the request was on its way: it may have started the music.
      await opened.player.pause();
    }
  };

  const play = (request: PlayRequest): void => {
    generation += 1;
    const mine = generation;
    clearTimeout(timer);
    // Safari lets the player start later only if it was unlocked in the click.
    device?.player.activateElement().catch(() => undefined);
    set({ ...IDLE, status: 'starting', request });
    start(request, mine).catch((error: unknown) => {
      if (mine === generation) {
        if (error instanceof PlaybackError && device !== null) {
          // Spotify no longer answers for this device; the next start connects anew.
          device.close();
          device = null;
        }
        stop(problemOf(error));
      }
    });
  };

  const again = ({ request, track }: PlayerState): void => {
    if (request !== null) {
      const resumable = track !== null && request.context?.startsWith('spotify:artist:') !== true;
      play(resumable ? { ...request, offset: track.uri } : request);
    }
  };

  return {
    getState: () => state,
    subscribe: (listener) => {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    play,
    toggle: () => {
      if (state.status === 'playing') {
        set({ position: positionAt(state, Date.now()), at: Date.now(), status: 'paused' });
        command(({ player }) => player.pause());
      } else if (state.status === 'paused') {
        set({ status: 'playing', at: Date.now(), problem: null });
        command(async ({ player }) => {
          await player.activateElement();
          await player.resume();
        });
      } else if (state.status === 'starting') {
        stop(null);
        command(({ player }) => player.pause());
      } else {
        again(state);
      }
    },
    next: () => {
      command(({ player }) => player.nextTrack());
    },
    previous: () => {
      command(({ player }) => player.previousTrack());
    },
    seek: (seconds) => {
      set({ position: seconds, at: Date.now() });
      command(({ player }) => player.seek(Math.round(seconds * 1000)));
    },
    setVolume: (volume) => {
      localStorage.setItem(VOLUME_KEY, String(volume));
      set({ volume });
      command(({ player }) => player.setVolume(volume));
    },
    reset: () => {
      const opened = device;
      device = null;
      opened?.close();
      tokens.clear();
      stop(null);
      set(IDLE);
    },
  };
}
