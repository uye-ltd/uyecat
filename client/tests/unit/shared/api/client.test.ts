import { describe, expect, it, vi } from 'vitest';

import { createApiClient, REQUEST_ID_HEADER } from '@/shared/api/client';
import {
  ApiError,
  getErrorMessage,
  getProblemCode,
  getRetryAt,
  isApiError,
  isTransientError,
  NetworkError,
} from '@/shared/api/errors';
import { meProfile } from '@/shared/api/generated';

const ME = { username: 'editor', roles: ['editor'] };

function jsonResponse(body: unknown, status = 200, contentType = 'application/json'): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': contentType } });
}

describe('createApiClient', () => {
  it('sends requests to the base URL with a request ID', async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(jsonResponse(ME));
    const client = createApiClient({
      baseUrl: 'https://api.example.com',
      fetch: fetchMock,
      createRequestId: () => 'req-1',
    });

    const { data } = await meProfile({ client });

    expect(data).toEqual(ME);
    const request = fetchMock.mock.calls[0]?.[0] as Request;
    expect(request.url).toBe('https://api.example.com/api/v1/me');
    expect(request.headers.get(REQUEST_ID_HEADER)).toBe('req-1');
  });

  it('keeps a request ID set by the caller', async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(jsonResponse(ME));
    const client = createApiClient({ baseUrl: 'https://api.example.com', fetch: fetchMock });

    await meProfile({ client, headers: { [REQUEST_ID_HEADER]: 'given' } });

    const request = fetchMock.mock.calls[0]?.[0] as Request;
    expect(request.headers.get(REQUEST_ID_HEADER)).toBe('given');
  });

  it('throws problem details as ApiError', async () => {
    const problem = { type: 'about:blank', title: 'Not Found', status: 404 };
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValue(jsonResponse(problem, 404, 'application/problem+json'));
    const client = createApiClient({
      baseUrl: 'https://api.example.com',
      fetch: fetchMock,
      createRequestId: () => 'req-2',
    });

    const error: unknown = await meProfile({ client }).catch((caught: unknown) => caught);

    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 404, problem, requestId: 'req-2', message: 'Not Found' });
    expect(isApiError(error, 404)).toBe(true);
    expect(isApiError(error, 500)).toBe(false);
  });

  it('throws ApiError without problem details for other error bodies', async () => {
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValue(new Response('upstream down', { status: 502 }));
    const client = createApiClient({ baseUrl: 'https://api.example.com', fetch: fetchMock });

    const error: unknown = await meProfile({ client }).catch((caught: unknown) => caught);

    expect(error).toMatchObject({
      status: 502,
      problem: undefined,
      message: 'Request failed with status 502',
    });
  });

  it('keeps response validation errors', async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(jsonResponse({ username: 1 }));
    const client = createApiClient({ baseUrl: 'https://api.example.com', fetch: fetchMock });

    const error: unknown = await meProfile({ client }).catch((caught: unknown) => caught);

    expect(error).not.toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ name: 'ZodError' });
  });

  it('throws failed fetch calls as NetworkError', async () => {
    const cause = new TypeError('Failed to fetch');
    const fetchMock = vi.fn<typeof fetch>().mockRejectedValue(cause);
    const client = createApiClient({ baseUrl: 'https://api.example.com', fetch: fetchMock });

    const error: unknown = await meProfile({ client }).catch((caught: unknown) => caught);

    expect(error).toBeInstanceOf(NetworkError);
    expect(error).toMatchObject({ cause });
  });

  it('keeps other errors without a response', async () => {
    const cause = new Error('aborted');
    const fetchMock = vi.fn<typeof fetch>().mockRejectedValue(cause);
    const client = createApiClient({ baseUrl: 'https://api.example.com', fetch: fetchMock });

    await expect(meProfile({ client })).rejects.toBe(cause);
  });
});

describe('getErrorMessage', () => {
  it('prefers the problem detail of an ApiError', () => {
    const problem = { title: 'Conflict', status: 409, detail: 'Already exists' };

    expect(getErrorMessage(new ApiError(409, problem, undefined))).toBe('Already exists');
    expect(getErrorMessage(new ApiError(409, { ...problem, detail: null }, undefined))).toBe(
      'Conflict',
    );
    expect(getErrorMessage(new ApiError(502, undefined, undefined))).toBe(
      'Request failed with status 502',
    );
  });

  it('explains network failures and hides other errors', () => {
    expect(getErrorMessage(new NetworkError(new TypeError('x')))).toMatch(/reach the server/);
    expect(getErrorMessage(new Error('Cannot read properties of undefined'))).toBe(
      'Something unexpected happened. Try again later.',
    );
  });
});

describe('a problem with retry_at', () => {
  const problem = {
    title: 'Service Unavailable',
    status: 503,
    code: 'source_quota',
    detail: 'Spotify refuses requests',
    retry_at: new Date(Date.now() + 1000).toISOString(),
  };
  const error = new ApiError(503, problem, undefined);

  it('says when to try again', () => {
    expect(getErrorMessage(error)).toMatch(
      /^Spotify refuses requests\. Try again \S+ \d\d:\d\d\.$/,
    );
    expect(getRetryAt(error)).toBe(problem.retry_at);
    expect(getProblemCode(error)).toBe('source_quota');
  });

  it('is not repeated at once, unlike other server errors', () => {
    expect(isTransientError(error)).toBe(false);
    expect(isTransientError(new ApiError(503, undefined, undefined))).toBe(true);
    expect(getRetryAt(new Error('x'))).toBeUndefined();
  });
});

describe('isApiError', () => {
  it('rejects other errors', () => {
    expect(isApiError(new Error('x'))).toBe(false);
  });
});

describe('isTransientError', () => {
  it.each([
    [new NetworkError(new TypeError('x')), true],
    [new ApiError(503, undefined, undefined), true],
    [new ApiError(429, undefined, undefined), true],
    [new ApiError(408, undefined, undefined), true],
    [new ApiError(404, undefined, undefined), false],
    [new ApiError(422, undefined, undefined), false],
    [new Error('invalid response'), false],
  ])('classifies %o as %s', (error, expected) => {
    expect(isTransientError(error)).toBe(expected);
  });
});
