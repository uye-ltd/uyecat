import { screen } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { describe, expect, it } from 'vitest';

import { mockDependencies, renderApp, server, TEST_API } from '@tests/support';

const CALLBACK = `${TEST_API}/api/v1/spotify/callback`;

describe('the page Spotify returns to', () => {
  it('hands code and state to the server once, in the body', async () => {
    const dependencies = mockDependencies();
    const sent: unknown[] = [];
    server.use(
      http.post(CALLBACK, async ({ request }) => {
        sent.push(await request.json());
        return new HttpResponse(null, { status: 204 });
      }),
    );

    renderApp('/spotify/callback', {
      ...dependencies,
      spotifyReturn: { state: 's', code: 'c', error: null },
    });

    expect(await screen.findByText('You are logged in to Spotify.')).toBeInTheDocument();
    expect(sent).toEqual([{ state: 's', code: 'c', error: null }]);
  });

  it('says why a login did not come about', async () => {
    const dependencies = mockDependencies();

    renderApp('/spotify/callback', {
      ...dependencies,
      spotifyReturn: { state: 's', code: null, error: 'access_denied' },
    });

    expect(await screen.findByRole('alert')).toHaveTextContent('You did not allow the access.');
  });

  it('has nothing to finish when opened by hand', async () => {
    renderApp('/spotify/callback');

    expect(await screen.findByText('There is no login to finish here.')).toBeInTheDocument();
  });
});
