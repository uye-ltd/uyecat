import { getErrorMessage, getProblemCode } from '@/shared/api';

/** What is in the way of playing, in words for the user. */
export interface PlayerProblem {
  readonly message: string;
  /** Whether logging in again on the Settings page helps. */
  readonly settings: boolean;
}

/** A failure that already has its words. */
export class PlaybackError extends Error {
  override readonly name = 'PlaybackError';
  readonly settings: boolean;

  constructor(message: string, settings = false) {
    super(message);
    this.settings = settings;
  }
}

export const PROBLEMS = {
  unsupported: 'This browser cannot play Spotify.',
  premium: 'Spotify Premium is required.',
  blocked: 'The browser blocked playback. Press Play to start.',
  track: 'Spotify could not play this track. Try another one.',
  moved: 'Spotify continued on another device. Press Play to listen here.',
  notStarted: 'Spotify did not start playing. Press Play to try again.',
  noDevice: 'The Spotify player did not start. Try again.',
  lost: 'The Spotify player lost its connection. Press Play to try again.',
  sdk: 'The Spotify player did not load. Check your connection and try again.',
  unreachable: 'Could not reach Spotify. Check your connection and try again.',
  limited: 'Spotify is limiting requests. Try again in a little while.',
} as const;

export const LOGIN_REJECTED = 'Spotify did not accept the login. Log in again.';

// The problems of `spotify/player-token` that a new login solves.
const LOGIN_CODES: ReadonlySet<string> = new Set([
  'spotify_player_not_logged_in',
  'spotify_player_scopes_missing',
  'spotify_player_renewal_refused',
]);

export function problemOf(error: unknown): PlayerProblem {
  if (error instanceof PlaybackError) {
    return { message: error.message, settings: error.settings };
  }
  return {
    message: getErrorMessage(error),
    settings: LOGIN_CODES.has(getProblemCode(error) ?? ''),
  };
}
