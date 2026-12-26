import type { SpotifyLogin, SpotifyReturn } from './spotify';

/** Port for the login to Spotify. */
export interface SpotifyRepository {
  read(): Promise<SpotifyLogin>;
  /** Starts a login and gives the address of Spotify to go to. */
  start(): Promise<string>;
  finish(sent: SpotifyReturn): Promise<void>;
  forget(): Promise<void>;
}
