import * as z from 'zod';

import { LOGIN_REJECTED, PlaybackError, PROBLEMS } from '../model/problems';

import type { TokenCache } from './token-cache';

const PLAY_URL = 'https://api.spotify.com/v1/me/player/play';
const TIMEOUT_MS = 10_000;
/** Spotify learns of a new device within a few seconds and answers 404 until then. */
const DEVICE_DELAYS_MS = [500, 1000, 1500, 2000, 3000];

/** What `/me/player/play` takes. */
export interface PlayBody {
  readonly context_uri?: string;
  readonly uris?: readonly string[];
  readonly offset?: { readonly uri: string };
}

const errorSchema = z.object({
  error: z.object({ message: z.string().exactOptional(), reason: z.string().exactOptional() }),
});

const NOT_LISTED = 'Add this Spotify account to the users of the app in the Spotify dashboard.';

/** Why Spotify forbade it, where it says so in a way that helps. */
function forbidden({ message = '', reason }: { message?: string; reason?: string }) {
  if (reason === 'PREMIUM_REQUIRED') {
    return new PlaybackError(PROBLEMS.premium);
  }
  if (/not (be )?registered|allowlist/i.test(message)) {
    return new PlaybackError(NOT_LISTED);
  }
  return /insufficient.*scope/i.test(message) ? new PlaybackError(LOGIN_REJECTED, true) : null;
}

async function refusal(response: Response): Promise<PlaybackError> {
  if (response.status === 429) {
    return new PlaybackError(PROBLEMS.limited);
  }
  const body: unknown = await response.json().catch(() => null);
  const said = errorSchema.safeParse(body).data?.error ?? {};
  const known = response.status === 403 ? forbidden(said) : null;
  return (
    known ??
    new PlaybackError(`Spotify could not start playback (${String(response.status)}). Try again.`)
  );
}

async function send(token: string, deviceId: string, body: PlayBody): Promise<Response> {
  try {
    return await fetch(`${PLAY_URL}?${new URLSearchParams({ device_id: deviceId }).toString()}`, {
      method: 'PUT',
      headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
  } catch {
    throw new PlaybackError(PROBLEMS.unreachable);
  }
}

/** Sends once, with a new token if Spotify rejects the first one. */
async function sendAuthorized(
  tokens: TokenCache,
  deviceId: string,
  body: PlayBody,
): Promise<Response> {
  const token = await tokens.get();
  const response = await send(token, deviceId, body);
  if (response.status !== 401) {
    return response;
  }
  const second = await send(await tokens.get(token), deviceId, body);
  if (second.status === 401) {
    throw new PlaybackError(LOGIN_REJECTED, true);
  }
  return second;
}

/**
 * Tells Spotify to play on the device. It is asked again only while it does not know the device
 * yet: every request counts towards the limits of the app.
 */
export async function startPlayback(
  tokens: TokenCache,
  deviceId: string,
  body: PlayBody,
  wanted: () => boolean,
): Promise<void> {
  for (let attempt = 0; wanted(); attempt += 1) {
    const response = await sendAuthorized(tokens, deviceId, body);
    if (response.ok) {
      return;
    }
    const delay = response.status === 404 ? DEVICE_DELAYS_MS[attempt] : undefined;
    if (delay === undefined) {
      throw await refusal(response);
    }
    await new Promise((resolve) => {
      setTimeout(resolve, delay);
    });
  }
}
