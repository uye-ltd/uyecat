import { HttpResponse } from 'msw';

/** An RFC 9457 problem as the server sends it. */
export const problem = (status: number, code: string, detail: string) =>
  HttpResponse.json(
    { type: 'about:blank', title: detail, status, code, detail },
    { status, headers: { 'Content-Type': 'application/problem+json' } },
  );
