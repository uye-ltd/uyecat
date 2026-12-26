import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { describe, expect, it } from 'vitest';

import { createCatalogReleases } from '@/shared/mocks/catalog-data';
import { mockDependencies, renderApp, server, TEST_API } from '@tests/support';

describe('search', () => {
  it('is reached by a key, and links the kinds that have pages', async () => {
    const user = userEvent.setup();
    renderApp('/');
    await screen.findByRole('heading', { name: 'New job' });
    await user.keyboard('{Control>}k{/Control}');
    const field = await screen.findByRole('searchbox', { name: 'Search the catalog' });
    expect(field).toHaveFocus();
    expect(screen.getByText('Type a name or a title.')).toBeInTheDocument();

    await user.type(field, 'night');
    const artists = await screen.findByRole('region', { name: 'Artists' });
    expect(within(artists).getByRole('link', { name: /Night Choir/ })).toHaveAttribute(
      'href',
      '/artists/2',
    );
    expect(screen.getByRole('region', { name: 'Labels' })).toHaveTextContent('Night Harbour');
    expect(
      within(artists).getByRole('link', { name: 'All artists matching “night”' }),
    ).toBeVisible();
  });

  it('leads to releases and tracks, with the age of Discogs data', async () => {
    const dependencies = mockDependencies();
    server.use(
      http.get(`${TEST_API}/api/v1/search`, () =>
        HttpResponse.json({
          artists: [],
          labels: [],
          releases: createCatalogReleases('main').slice(0, 1),
          tracks: [
            {
              id: 1,
              title: 'Low Water',
              artists: ['Glass Orchard'],
              release_title: 'Low Tide',
              source: 'spotify',
              added_at: '2026-05-01T10:00:00Z',
              marks: { favourite: false, hidden: false, noted: false, tags: [] },
              cover_url: null,
              duration_ms: 1000,
              explicit: null,
              isrc: null,
              year: 2025,
            },
          ],
        }),
      ),
    );
    renderApp('/search?q=low', dependencies);
    const releases = await screen.findByRole('region', { name: 'Releases' });
    expect(releases).toHaveTextContent('Low Tide');
    expect(releases).toHaveTextContent('Discogs data of');
    expect(within(releases).getByRole('link', { name: /Low Tide/ })).toBeInTheDocument();
    expect(
      within(releases).getByRole('link', { name: 'All releases matching “low”' }),
    ).toHaveAttribute('href', '/releases?q=low');
    expect(screen.getByRole('region', { name: 'Tracks' })).toHaveTextContent('Low Water');
  });

  it('says that nothing matches', async () => {
    renderApp('/search?q=zzz');
    expect(await screen.findByText('Nothing in the catalog matches “zzz”.')).toBeInTheDocument();
  });
});
