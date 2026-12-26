import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { describe, expect, it, vi } from 'vitest';

import { createSpotifyLogin } from '@/shared/mocks/management-handlers';
import { createOverview } from '@/shared/mocks/overview-data';
import { mockDependencies, renderApp, server, TEST_API } from '@tests/support';

const API = `${TEST_API}/api/v1`;

const region = (name: string) => screen.findByRole('region', { name });

function loginIs(changes: Parameters<typeof createSpotifyLogin>[0]) {
  server.use(
    http.get(`${API}/spotify/login`, () => HttpResponse.json(createSpotifyLogin(changes))),
  );
}

describe('the Spotify account', () => {
  it('says who is logged in, what for, and logs out after a question', async () => {
    const user = userEvent.setup();
    renderApp('/settings');
    const account = within(await region('Spotify account'));

    expect(await account.findByText('Logged in as Demo Listener')).toBeInTheDocument();
    expect(account.getByText(/It allows: user-follow-read/)).toBeInTheDocument();
    await user.click(account.getByRole('button', { name: 'Log out' }));
    const question = within(await screen.findByRole('alertdialog'));
    await user.click(question.getByRole('button', { name: 'Log out' }));

    expect(await account.findByText('Not logged in')).toBeInTheDocument();
    expect(account.getByRole('button', { name: 'Log in to Spotify' })).toBeEnabled();
  });

  it('goes to Spotify for a login', async () => {
    const user = userEvent.setup();
    const assign = vi.spyOn(window.location, 'assign').mockImplementation(() => undefined);
    renderApp('/settings');
    const account = within(await region('Spotify account'));

    await user.click(await account.findByRole('button', { name: 'Log in again' }));

    await vi.waitFor(() => {
      expect(assign).toHaveBeenCalledWith('https://accounts.spotify.com/authorize?state=mock');
    });
  });

  it('says what a login lacks and that its renewal was refused', async () => {
    const dependencies = mockDependencies();
    loginIs({
      display_name: null,
      missing_scopes: ['playlist-read-private'],
      renewal_failed_at: '2026-12-20T10:00:00Z',
    });
    renderApp('/settings', dependencies);
    const account = within(await region('Spotify account'));

    expect(await account.findByText('Logged in')).toBeInTheDocument();
    expect(account.getByText(/It lacks: playlist-read-private/)).toBeInTheDocument();
    expect(account.getByText(/refused to renew the login/)).toBeInTheDocument();
  });

  it.each([
    [{ redirect_uri: 'http://127.0.0.1:1/spotify/callback' }, /Open it there to log in/],
    [
      { redirect_uri: null, missing_variables: ['UYECAT_API_SPOTIFY_REDIRECT_URI'] },
      /set UYECAT_API_SPOTIFY_REDIRECT_URI on the server/,
    ],
  ])('cannot log in from here: %o', async (changes, words) => {
    const dependencies = mockDependencies();
    loginIs({ logged_in: false, ...changes });
    renderApp('/settings', dependencies);
    const account = within(await region('Spotify account'));

    expect(await account.findByText(words)).toBeInTheDocument();
    expect(account.getByRole('button', { name: 'Log in to Spotify' })).toBeDisabled();
  });
});

describe('the sources and the catalog', () => {
  it('names the variables to set, never values', async () => {
    const dependencies = mockDependencies();
    const overview = createOverview();
    server.use(
      http.get(`${API}/overview`, () =>
        HttpResponse.json({
          ...overview,
          sources: overview.sources.map((source) => ({
            ...source,
            configured: source.source !== 'discogs',
            missing_variables: source.source === 'discogs' ? ['UYECAT_DISCOGS_TOKEN'] : [],
          })),
        }),
      ),
    );
    renderApp('/settings', dependencies);
    const sources = within(await region('Sources'));

    expect(await sources.findByText(/set UYECAT_DISCOGS_TOKEN/)).toBeInTheDocument();
    expect(sources.getAllByText('Configured')).toHaveLength(2);
  });

  it('asks the worker to parse stored responses again', async () => {
    const user = userEvent.setup();
    renderApp('/settings');
    const catalog = within(await region('Catalog'));
    const key = await catalog.findByRole('button', { name: 'Parse stored responses again' });

    await user.click(key);

    expect(await catalog.findByText('Asked for, and waits for a worker.')).toBeInTheDocument();
    expect(key).toBeDisabled();
  });

  it.each([
    [{ running_since: '2026-12-01T10:00:00Z', done: 500, total: 2000 }, /500 of 2,000 responses/],
    [{ finished_at: '2026-12-01T10:00:00Z', done: 2000 }, /after 2,000 responses/],
    [{ finished_at: '2026-12-01T10:00:00Z', error: 'unexpected KeyError' }, /The last run failed/],
  ])('says how parsing goes: %o', async (run, words) => {
    const dependencies = mockDependencies();
    server.use(
      http.get(`${API}/catalog/reparse`, () =>
        HttpResponse.json({
          requested_at: null,
          running_since: null,
          finished_at: null,
          error: null,
          done: 0,
          total: null,
          ...run,
        }),
      ),
    );
    renderApp('/settings', dependencies);

    expect(await within(await region('Catalog')).findByText(words)).toBeInTheDocument();
  });
});

describe('the scan settings', () => {
  it('saves one by itself and brings back its default', async () => {
    const user = userEvent.setup();
    renderApp('/settings');
    const scans = within(await region('Scans'));
    const field = await scans.findByRole('textbox', { name: 'Requests per turn' });
    const back = scans.getByRole('button', { name: 'Back to default: Requests per turn' });
    expect(back).toBeDisabled();

    await user.clear(field);
    await user.type(field, '50');
    await user.click(scans.getByRole('button', { name: 'Save: Requests per turn' }));
    await vi.waitFor(() => {
      expect(back).toBeEnabled();
    });
    await user.click(back);

    await vi.waitFor(() => {
      expect(field).toHaveValue('200');
    });
  });

  it('refuses what is no number, and shows what the server refuses', async () => {
    const user = userEvent.setup();
    renderApp('/settings');
    const scans = within(await region('Scans'));
    const field = await scans.findByRole('textbox', { name: 'Spotify: daily ceiling' });
    const save = scans.getByRole('button', { name: 'Save: Spotify: daily ceiling' });

    await user.clear(field);
    await user.type(field, 'many');
    await user.click(save);
    expect(scans.getByText('Enter a whole number.')).toBeInTheDocument();

    await user.clear(field);
    await user.type(field, '-1');
    await user.click(save);
    expect(
      await scans.findByText('Input should be greater than or equal to 0'),
    ).toBeInTheDocument();

    await user.clear(field);
    await user.click(save);
    await vi.waitFor(() => {
      expect(field).toHaveAttribute('placeholder', 'No limit');
      expect(save).toBeDisabled();
    });
  });
});

describe('the notifications', () => {
  it('send a test message and say when it went', async () => {
    const user = userEvent.setup();
    renderApp('/settings');
    const panel = within(await region('Telegram'));

    await user.click(await panel.findByRole('button', { name: 'Send a test message' }));

    expect(await panel.findByText('A message waits for a worker to send it.')).toBeInTheDocument();
    expect(await panel.findByText(/Last message sent/, {}, { timeout: 4000 })).toBeInTheDocument();
  });

  it('say that Telegram is not configured, or what failed last', async () => {
    const dependencies = mockDependencies();
    server.use(
      http.get(`${API}/notifications`, () =>
        HttpResponse.json({
          configured: false,
          pending: 0,
          last_sent_at: null,
          error: 'tg-alerter did not answer',
          error_at: '2026-12-20T10:00:00Z',
        }),
      ),
    );
    renderApp('/settings', dependencies);
    const panel = within(await region('Telegram'));

    expect(await panel.findByText(/Telegram is not configured/)).toBeInTheDocument();
    expect(panel.getByText('Last failure: tg-alerter did not answer')).toBeInTheDocument();
    expect(panel.queryByRole('button', { name: 'Send a test message' })).not.toBeInTheDocument();
  });

  it('switches a kind of message off', async () => {
    const user = userEvent.setup();
    renderApp('/settings');
    const panel = within(await region('Telegram'));
    const box = await panel.findByRole('checkbox', { name: /long job has finished/ });
    expect(box).toBeChecked();

    await user.click(box);

    await vi.waitFor(() => {
      expect(box).not.toBeChecked();
    });
  });
});
