import type { SpotifyPlayerTokenOut } from '@/shared/api';

/** An access token of the Spotify login and when it runs out. The wire model is the domain. */
export type PlayerToken = SpotifyPlayerTokenOut;

/** Port for the token the player plays with. */
export interface PlayerTokenRepository {
  token(): Promise<PlayerToken>;
}
