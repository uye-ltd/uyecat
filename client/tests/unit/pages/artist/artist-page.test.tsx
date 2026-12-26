import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http } from 'msw';
import { describe, expect, it } from 'vitest';

import { problem } from '@/shared/mocks/problem';
import { mockDependencies, renderApp, server, TEST_API } from '@tests/support';

const API = `${TEST_API}/api/v1`;

const region = async (name: string) => screen.findByRole('region', { name });

describe('the page of an artist', () => {
  it('tells releases, collaborators, completeness and where the data comes from', async () => {
    renderApp('/artists/1');

    expect(await screen.findByRole('heading', { name: 'Glass Orchard', level: 1 })).toBeVisible();
    const releases = await region('Discography');
    expect(await within(releases).findByText('Low Tide')).toBeInTheDocument();
    expect(await region('Appearances')).toHaveTextContent('Borrowed Light');
    expect(await region('Collaborators')).toHaveTextContent('Night Choir');
    const completeness = await region('Completeness');
    expect(completeness).toHaveTextContent('8 of 12 releases listed');
    expect(completeness).toHaveTextContent('8 releases stored');
    const provenance = await region('Where the data comes from');
    expect(provenance).toHaveTextContent('The entry started from it');
    expect(provenance).toHaveTextContent('Matched by name');
    expect(screen.getByText(/^Discogs data of/, { selector: 'h1 + span' })).toBeInTheDocument();
    // The titles of releases have no page to lead to yet.
    expect(within(releases).queryByRole('link', { name: 'Low Tide' })).not.toBeInTheDocument();
    expect(document.title).toBe('Artist · uyecat');
  });

  it('shows one type of releases', async () => {
    const user = userEvent.setup();
    renderApp('/artists/1');
    await user.click(await screen.findByRole('combobox', { name: 'Type' }));
    await user.click(await screen.findByRole('option', { name: 'Singles (1)' }));
    const releases = await region('Discography');
    await waitFor(() => {
      expect(within(releases).queryByText('Low Tide')).not.toBeInTheDocument();
    });
    expect(releases).toHaveTextContent('Slow Weather');
  });

  it('opens a job filled in for a source, previewed and not started', async () => {
    const user = userEvent.setup();
    const posted: string[] = [];
    server.events.on('request:start', ({ request }) => {
      if (request.method === 'POST') {
        posted.push(new URL(request.url).pathname);
      }
    });
    renderApp('/artists/1');
    await user.click(await screen.findByRole('link', { name: 'Load the rest from Spotify' }));

    expect(await screen.findByRole('heading', { name: 'New job', level: 1 })).toBeInTheDocument();
    expect(await screen.findByRole('textbox', { name: 'Artist name or link' })).toHaveValue(
      'Glass Orchard',
    );
    expect(await screen.findByRole('listitem', { name: 'Spotify' })).toHaveTextContent('Requests');
    // The source has been matched already: it is priced, not searched by name.
    expect(posted).toEqual(['/api/v1/preview/cost']);
  });

  it('follows an entry that a rebuild has given another id', async () => {
    renderApp('/artists/999?key=spotify%3Aold');
    expect(await screen.findByRole('heading', { name: 'Glass Orchard', level: 1 })).toBeVisible();
  });

  it.each(['/artists/999', '/artists/999?key=spotify%3Agone', '/artists/nobody'])(
    'says that %s leads nowhere and offers search',
    async (path) => {
      const user = userEvent.setup();
      renderApp(path);
      expect(await screen.findByRole('heading', { name: 'No such artist' })).toBeVisible();
      await user.click(screen.getByRole('link', { name: 'Search the catalog' }));
      expect(await screen.findByRole('searchbox', { name: 'Search the catalog' })).toHaveFocus();
    },
  );

  it('reports a failure', async () => {
    const dependencies = mockDependencies();
    server.use(http.get(`${API}/artists/1`, () => problem(500, 'error', 'the database is away')));
    renderApp('/artists/1', dependencies);
    expect(await screen.findByText('Could not load the artist')).toBeInTheDocument();
  });
});
