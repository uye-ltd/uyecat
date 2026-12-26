import type { SpotifyLoginOut, SpotifyReturn as Sent } from '@/shared/api';

/** The login to Spotify, without its tokens. The wire model is the domain. */
export type SpotifyLogin = SpotifyLoginOut;
/** What Spotify sent back in the address of the callback page. */
export type SpotifyReturn = Sent;
