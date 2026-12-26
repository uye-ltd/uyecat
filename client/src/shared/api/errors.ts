import { formatMoment } from '@/shared/lib/time';

import type { Problem } from './generated';

/** HTTP error response; carries RFC 9457 problem details when the backend sends them. */
export class ApiError extends Error {
  override readonly name = 'ApiError';
  readonly status: number;
  readonly problem: Problem | undefined;
  readonly requestId: string | undefined;

  constructor(status: number, problem: Problem | undefined, requestId: string | undefined) {
    super(problem?.title ?? `Request failed with status ${String(status)}`);
    this.status = status;
    this.problem = problem;
    this.requestId = requestId;
  }
}

/** Narrows `error` to an `ApiError`, optionally with a specific status. */
export function isApiError(error: unknown, status?: number): error is ApiError {
  return error instanceof ApiError && (status === undefined || error.status === status);
}

/** Request that got no response: offline, DNS, CORS, or an aborted connection. */
export class NetworkError extends Error {
  override readonly name = 'NetworkError';

  constructor(cause: unknown) {
    super('Network request failed', { cause });
  }
}

const TRANSIENT_STATUSES = new Set([408, 429]);

/**
 * Whether repeating the request at once may succeed: no response, a timeout, rate limiting, or a
 * server error. A problem that names `retry_at` will not.
 */
export function isTransientError(error: unknown): boolean {
  if (error instanceof NetworkError) {
    return true;
  }
  if (!(error instanceof ApiError) || getRetryAt(error) !== undefined) {
    return false;
  }
  return error.status >= 500 || TRANSIENT_STATUSES.has(error.status);
}

/** Machine-readable code of an API problem, such as `source_quota`. */
export function getProblemCode(error: unknown): string | undefined {
  return error instanceof ApiError ? (error.problem?.code ?? undefined) : undefined;
}

/** When a source that refuses requests answers again, as an ISO time. */
export function getRetryAt(error: unknown): string | undefined {
  return error instanceof ApiError ? (error.problem?.retry_at ?? undefined) : undefined;
}

function describeProblem(error: ApiError): string {
  const detail = error.problem?.detail;
  const message = typeof detail === 'string' && detail !== '' ? detail : error.message;
  const retryAt = getRetryAt(error);
  return retryAt === undefined ? message : `${message}. Try again ${formatMoment(retryAt)}.`;
}

/** Describes a failure in words that can be shown to the user. */
export function getErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    return describeProblem(error);
  }
  if (error instanceof NetworkError) {
    return 'Could not reach the server. Check your connection and try again.';
  }
  return 'Something unexpected happened. Try again later.';
}
