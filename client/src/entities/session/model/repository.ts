import type { Session } from './session';

/** Port for the session; `me` does not fail for a signed-out visitor or a refused account. */
export interface SessionRepository {
  me(): Promise<Session>;
  /** Ends the session at the gateway. */
  signOut(): Promise<void>;
}
