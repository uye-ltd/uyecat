import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http } from 'msw';
import { describe, expect, it, vi } from 'vitest';

import { problem } from '@/shared/mocks/problem';
import { mockDependencies, renderApp, server, TEST_API } from '@tests/support';

const API = `${TEST_API}/api/v1`;

const region = async (name: string) => screen.findByRole('region', { name });
const record = async (name: string) =>
  within(await region('Why these records are one release')).getByRole('listitem', { name });

describe('the page of a release', () => {
  it('tells every edition with its tracks, guests and credits', async () => {
    const user = userEvent.setup();
    renderApp('/releases/101');

    expect(await screen.findByRole('heading', { name: 'Low Tide', level: 1 })).toBeVisible();
    expect(screen.getAllByRole('link', { name: 'Night Harbour Records' })[0]).toBeVisible();
    expect(screen.getByText('Saved in your library')).toBeInTheDocument();
    const spotify = await region('Tracks of spotify:lowtide');
    expect(spotify).toHaveTextContent('ZZAAA2600002');
    expect(spotify).toHaveTextContent('3:05');
    expect(within(spotify).getByRole('link', { name: 'Tidewater' })).toHaveAttribute(
      'href',
      '/tracks/1',
    );
    expect(within(spotify).getByRole('link', { name: 'Night Choir' })).toBeInTheDocument();
    const editions = await region('Editions');
    expect(editions).toHaveTextContent('Mixed By M. Example (tracks 1 to 2)');
    expect(editions).toHaveTextContent('Discogs data of');
    expect(screen.getAllByRole('img', { name: 'Cover of Low Tide' })).not.toHaveLength(0);

    // The second edition is read when it is opened; it has no tracks, and a job can load it.
    await user.click(
      within(editions).getByText('bandcamp', { exact: false, selector: 'summary span' }),
    );
    expect(await screen.findByRole('link', { name: 'Load this release' })).toHaveAttribute(
      'href',
      expect.stringContaining('/jobs/new?goal=bandcamp_release'),
    );
    expect(screen.getByRole('img', { name: 'No cover of Low Tide' })).toBeInTheDocument();
  });

  it('says which records cannot be unlinked and why', async () => {
    renderApp('/releases/101');
    const panel = await region('Why these records are one release');
    expect(within(panel).getAllByText(/it was matched with nothing/)).toHaveLength(2);
    expect(await record('Bandcamp bandcamp:album:9')).toHaveTextContent('Suggested, not joined');
    expect(within(panel).queryByRole('button', { name: 'Unlink bandcamp:album:9' })).toBeNull();
  });

  it('unlinks after asking, says when it takes effect, and takes it back', async () => {
    const user = userEvent.setup();
    renderApp('/releases/101');
    const found = await record('Discogs discogs:501');

    const unlink = within(found).getByRole('button', { name: 'Unlink discogs:501' });
    await waitFor(() => {
      expect(unlink).toBeEnabled();
    });
    await user.click(unlink);
    const dialog = await screen.findByRole('alertdialog', { name: 'Unlink this record?' });
    await user.click(within(dialog).getByRole('button', { name: 'Unlink' }));

    expect(await within(found).findByText(/Takes effect at the next/)).toBeInTheDocument();
    expect(found).toHaveTextContent('A catalog build is due.');
    await user.click(within(found).getByRole('button', { name: 'Undo unlinking discogs:501' }));
    expect(
      await within(found).findByRole('button', { name: 'Unlink discogs:501' }),
    ).toBeInTheDocument();
  });

  it('says why a decision was refused', async () => {
    const user = userEvent.setup();
    const dependencies = mockDependencies();
    server.use(
      http.post(`${API}/matches/decisions`, () => problem(422, 'invalid', 'no such record')),
    );
    renderApp('/releases/101', dependencies);
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    const found = await record('Discogs discogs:501');
    const unlink = within(found).getByRole('button', { name: 'Unlink discogs:501' });
    await waitFor(() => {
      expect(unlink).toBeEnabled();
    });
    await user.click(unlink);
    await user.click(
      within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Unlink' }),
    );
    expect(await within(found).findByRole('alert')).toBeInTheDocument();
  });

  it('shows the stored record on demand and copies it', async () => {
    const user = userEvent.setup();
    const asked: string[] = [];
    server.events.on('request:start', ({ request }) => {
      if (new URL(request.url).pathname === '/api/v1/records') {
        asked.push(request.url);
      }
    });
    renderApp('/releases/101');
    const found = await record('Discogs discogs:501');
    expect(asked).toEqual([]);

    await user.click(within(found).getByRole('button', { name: 'Raw JSON of discogs:501' }));
    const dialog = await screen.findByRole('dialog', { name: 'Stored record of Low Tide' });
    expect(await within(dialog).findByText(/"id": "discogs:501"/)).toBeInTheDocument();
    expect(dialog).toHaveTextContent('Discogs data fetched');
    await user.click(within(dialog).getByRole('button', { name: 'Copy JSON of releases' }));
    expect(await screen.findByText('JSON copied')).toBeInTheDocument();
    await expect(navigator.clipboard.readText()).resolves.toContain('"title": "Low Tide"');
  });

  it('says that nothing is stored where the API has no response of a record', async () => {
    const user = userEvent.setup();
    const dependencies = mockDependencies();
    server.use(http.get(`${API}/records`, () => problem(404, 'not_found', 'no stored response')));
    renderApp('/releases/101', dependencies);
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    const found = await record('Discogs discogs:501');
    await user.click(within(found).getByRole('button', { name: 'Raw JSON of discogs:501' }));
    expect(
      await screen.findByText('No response of the source is stored for this record.'),
    ).toBeInTheDocument();
  });

  it.each([
    [[], 'No response of the source is stored for this record.'],
    [
      [
        {
          endpoint: 'albums',
          fetched_at: '2026-01-01T00:00:00Z',
          size: 2_000_000,
          data: null,
          truncated: true,
        },
      ],
      'This response is too large to show.',
    ],
  ])('says what of a record it cannot show', async (items, words) => {
    const user = userEvent.setup();
    const dependencies = mockDependencies();
    server.use(http.get(`${API}/records`, () => Response.json({ key: 'spotify:lowtide', items })));
    renderApp('/releases/101', dependencies);
    const panel = await region('Why these records are one release');
    await user.click(
      within(panel).getAllByRole('button', { name: 'Raw JSON of spotify:lowtide' })[0]!,
    );
    expect(await screen.findByText(words)).toBeInTheDocument();
  });

  it('follows a release that a rebuild has given another id', async () => {
    renderApp('/releases/999?key=spotify%3Aold');
    expect(await screen.findByRole('heading', { name: 'Low Tide', level: 1 })).toBeVisible();
  });

  it.each(['/releases/999', '/releases/999?key=spotify%3Agone', '/releases/nothing'])(
    'says that %s leads nowhere',
    async (path) => {
      renderApp(path);
      expect(await screen.findByRole('heading', { name: 'No such release' })).toBeVisible();
    },
  );
});
