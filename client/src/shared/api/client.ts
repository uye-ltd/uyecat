import { ApiError, NetworkError } from './errors';
import { createClient, createConfig } from './generated/client';
import type { Client } from './generated/client';
import { zProblem } from './generated/zod.gen';

export type ApiClient = Client;

export const REQUEST_ID_HEADER = 'X-Request-ID';

export interface ApiClientOptions {
  /** Origin of the API; empty for the page origin. */
  readonly baseUrl: string;
  readonly fetch?: typeof fetch;
  readonly createRequestId?: () => string;
}

/**
 * Creates an HTTP client for the generated SDK. Requests carry an `X-Request-ID`; error responses
 * are thrown as `ApiError` and failed `fetch` calls as `NetworkError`.
 */
export function createApiClient(options: ApiClientOptions): ApiClient {
  const { baseUrl, createRequestId = () => crypto.randomUUID() } = options;
  const client = createClient(
    createConfig({
      baseUrl,
      throwOnError: true,
      ...(options.fetch ? { fetch: options.fetch } : {}),
    }),
  );

  client.interceptors.request.use((request) => {
    if (!request.headers.has(REQUEST_ID_HEADER)) {
      request.headers.set(REQUEST_ID_HEADER, createRequestId());
    }
    return request;
  });

  client.interceptors.error.use((error, response, request) => {
    // `fetch` rejects with a TypeError when no response arrives.
    if (response === undefined) {
      return error instanceof TypeError ? new NetworkError(error) : error;
    }
    // Keep response validation errors (successful status).
    if (response.ok) {
      return error;
    }
    const problem = zProblem.safeParse(error);
    return new ApiError(
      response.status,
      problem.success ? problem.data : undefined,
      request?.headers.get(REQUEST_ID_HEADER) ?? undefined,
    );
  });

  return client;
}
