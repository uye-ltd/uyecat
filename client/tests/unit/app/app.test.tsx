import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { describe, expect, it } from 'vitest';

import { createOverview } from '@/shared/mocks/overview-data';
import { problem } from '@/shared/mocks/problem';
import { mockDependencies, renderApp, server, TEST_API } from '@tests/support';

const API = `${TEST_API}/api/v1`;

describe('the session', () => {
  it('asks a signed-out visitor to sign in and come back', async () => {
    const dependencies = mockDependencies();
    server.use(http.get(`${API}/me`, () => problem(401, 'login_required', 'log in')));

    renderApp('/somewhere?a=1', dependencies);

    expect(await screen.findByRole('link', { name: 'Sign in' })).toHaveAttribute(
      'href',
      '/auth/login?next=%2Fsomewhere%3Fa%3D1',
    );
  });

  it('tells an account without the role that it has no access', async () => {
    const dependencies = mockDependencies();
    server.use(http.get(`${API}/me`, () => problem(403, 'editor_required', 'only editors')));

    renderApp('/', dependencies);

    expect(await screen.findByRole('heading', { name: 'No access' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Sign out' })).toBeVisible();
  });

  it('offers to try again when the session cannot be checked', async () => {
    const dependencies = mockDependencies();
    server.use(
      http.get(`${API}/me`, () => problem(503, 'identity_unavailable', 'Try later'), {
        once: true,
      }),
    );
    renderApp('/', dependencies);

    await userEvent.click(await screen.findByRole('button', { name: 'Try again' }));

    expect(await screen.findByRole('navigation', { name: 'Main' })).toBeVisible();
  });

  it('asks to sign in again when a later request is refused', async () => {
    const dependencies = mockDependencies();
    let over = false;
    server.use(
      http.get(`${API}/me`, () => (over ? problem(401, 'login_required', 'log in') : undefined)),
      http.get(`${API}/overview`, () => {
        over = true;
        return problem(401, 'login_required', 'log in');
      }),
    );

    renderApp('/', dependencies);

    expect(await screen.findByRole('link', { name: 'Sign in' })).toBeVisible();
  });

  it('signs out', async () => {
    renderApp('/');

    await userEvent.click(await screen.findByRole('button', { name: 'Sign out' }));

    expect(await screen.findByRole('link', { name: 'Sign in' })).toBeVisible();
  });

  it('says that signing out failed', async () => {
    const dependencies = mockDependencies();
    server.use(
      http.post(`${TEST_API}/auth/logout`, () => problem(503, 'identity_unavailable', 'Later')),
    );
    renderApp('/', dependencies);

    await userEvent.click(await screen.findByRole('button', { name: 'Sign out' }));

    expect(await screen.findAllByText('Could not sign out')).not.toHaveLength(0);
  });
});

describe('the frame', () => {
  it('switches the theme and remembers it', async () => {
    renderApp('/');

    await userEvent.click(await screen.findByRole('button', { name: 'Dark theme' }));

    expect(document.documentElement).toHaveAttribute('data-theme', 'dark');
    expect(localStorage.getItem('uyecat.theme')).toBe('dark');
    await userEvent.click(screen.getByRole('button', { name: 'Light theme' }));
    expect(document.documentElement).toHaveAttribute('data-theme', 'light');
    localStorage.clear();
  });

  it('shows unknown addresses as such', async () => {
    renderApp('/nothing');

    expect(await screen.findByRole('heading', { name: 'Page not found' })).toBeVisible();
  });
});

describe('the dashboard', () => {
  it('shows sources, quotas, what needs the user and the catalog', async () => {
    renderApp('/');

    const table = await screen.findByRole('table', { name: 'State of the sources' });
    expect(within(table).getByRole('row', { name: /Discogs.*190 of 512 releases/ })).toBeVisible();
    expect(within(table).getByRole('row', { name: /Spotify.*Waiting until/ })).toBeVisible();
    const quotas = screen.getByRole('region', { name: 'Quotas' });
    expect(quotas).toHaveTextContent('3,900 of your ceiling of 5,000');
    expect(quotas).toHaveTextContent('Refused by the source (albums). Continues');
    expect(screen.getByRole('region', { name: 'Needs attention' })).toHaveTextContent(
      'A job failed: Glass Orchard, Discogs',
    );
    expect(screen.getByRole('region', { name: 'Collection' })).toHaveTextContent(
      'Behind the stored data',
    );
  });

  it('says what a source lacks and when nothing needs the user', async () => {
    const dependencies = mockDependencies();
    const overview = createOverview();
    const [spotify, discogs, bandcamp] = overview.sources;
    server.use(
      http.get(`${API}/overview`, () =>
        HttpResponse.json({
          ...overview,
          counts: { total: 2, running: 0, queued: 0, waiting: 1, paused: 1 },
          attention: [],
          sources: [
            {
              ...spotify,
              login: { logged_in: false, missing_scopes: [], renewal_failed: false },
              waiting: [],
            },
            {
              ...discogs,
              configured: false,
              running: { ...discogs?.running, total: null },
              waiting: [{ reason: 'daily_ceiling', until: overview.generated_at, endpoint: '' }],
              daily_ceiling: 100,
            },
            {
              ...bandcamp,
              login: { logged_in: true, missing_scopes: ['x'], renewal_failed: false },
            },
          ],
          build: { ...overview.build, due: false, built_at: null, next_at: null },
        }),
      ),
    );

    renderApp('/', dependencies);

    const sources = await screen.findByRole('region', { name: 'Sources' });
    expect(sources).toHaveTextContent('Login needed');
    expect(sources).toHaveTextContent('Not configured');
    expect(sources).toHaveTextContent('Login lacks permissions');
    expect(screen.getByRole('region', { name: 'Running and queued' })).toHaveTextContent(
      '1 waiting, 1 paused',
    );
    expect(screen.getByRole('region', { name: 'Quotas' })).toHaveTextContent(
      'Daily ceiling reached. Continues',
    );
    expect(screen.getByText('Nothing needs you.')).toBeVisible();
    expect(screen.getByRole('region', { name: 'Collection' })).toHaveTextContent(
      'Nothing to build yet',
    );
  });

  it.each([
    [{ running_since: new Date().toISOString() }, 'Building since'],
    [{ error: 'out of disk' }, 'The last build failed'],
    [{ requested_at: new Date().toISOString() }, 'A build is requested'],
    [{ due: false }, 'Up to date'],
  ])('describes the build %o', async (change, expected) => {
    const dependencies = mockDependencies();
    const overview = createOverview();
    server.use(
      http.get(`${API}/overview`, () =>
        HttpResponse.json({ ...overview, build: { ...overview.build, ...change } }),
      ),
    );

    renderApp('/', dependencies);

    await waitFor(() => {
      expect(screen.getByRole('region', { name: 'Collection' })).toHaveTextContent(expected);
    });
  });

  it('offers to try again when it cannot be loaded', async () => {
    const dependencies = mockDependencies();
    server.use(
      http.get(`${API}/overview`, () => problem(503, 'database_unavailable', 'No database'), {
        once: true,
      }),
    );
    renderApp('/', dependencies);

    await userEvent.click(await screen.findByRole('button', { name: 'Try again' }));

    expect(await screen.findByRole('table', { name: 'State of the sources' })).toBeVisible();
  });

  it('polls as often as the answer asks and keeps the last answer when a poll fails', async () => {
    const dependencies = mockDependencies();
    let reads = 0;
    server.use(
      http.get(`${API}/overview`, () => {
        reads += 1;
        return reads === 1
          ? HttpResponse.json({ ...createOverview(), poll_after_seconds: 1 })
          : problem(503, 'database_unavailable', 'No database');
      }),
    );

    renderApp('/', dependencies);

    expect(await screen.findByText(/Not up to date/, {}, { timeout: 4000 })).toBeInTheDocument();
    expect(screen.getByRole('table', { name: 'State of the sources' })).toBeVisible();
    await waitFor(() => {
      expect(reads).toBeGreaterThan(1);
    });
  });
});
