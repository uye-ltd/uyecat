/** Server addresses of the gateway's login flow. */
export const AUTH_PATHS = {
  signIn: '/auth/login',
  signOut: '/auth/logout',
} as const;

/** Address that signs in and comes back to the path `next`. */
export function authUrl(address: string, next: string): string {
  return `${address}?next=${encodeURIComponent(next)}`;
}
