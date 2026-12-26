import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { describe, expect, it } from 'vitest';

import { createArtistDetail, createArtists } from '@/shared/mocks/catalog-data';
import { mockDependencies, renderApp, server, TEST_API } from '@tests/support';

const API = `${TEST_API}/api/v1`;
const NOBODY = { items: [], next_cursor: null };

/** An artist of whom the sources say little, and others only half. */
function sparse() {
  const [first] = createArtists();
  if (first === undefined) {
    throw new Error('no artists');
  }
  const detail = createArtistDetail(first);
  const [spotify] = detail.links;
  const [counted] = detail.completeness;
  if (spotify === undefined || counted === undefined) {
    throw new Error('no records');
  }
  return {
    ...detail,
    appearances: 0,
    release_counts: {},
    library: { ...detail.library, followed: false, saved_tracks: 1, saved_albums_before: 1 },
    completeness: [
      { ...counted, state: 'complete', releases_missing: null, collected_at: null, job: null },
      { ...counted, source: 'discogs', key: null, releases_listed: null, releases_stored: 1 },
      { ...counted, source: 'bandcamp', releases_listed: null, releases_stored: null, job: null },
    ],
    links: [
      { ...spotify, name: 'The Glass Orchard', status: 'confirmed', method: 'decision', tasks: [] },
      {
        ...spotify,
        key: 'discogs:5',
        name: '',
        url: null,
        status: 'pending',
        confidence: 0.6,
        method: 'guess_work',
        fetched_at: null,
        first_seen_at: null,
        tasks: [],
      },
    ],
  };
}

describe('an artist the sources say little about', () => {
  it('says what is unknown', async () => {
    const dependencies = mockDependencies();
    server.use(
      http.get(`${API}/artists/1`, () => HttpResponse.json(sparse())),
      http.get(`${API}/artists/1/collaborators`, () => HttpResponse.json(NOBODY)),
      http.get(`${API}/releases`, () => HttpResponse.json(NOBODY)),
    );
    renderApp('/artists/1', dependencies);

    expect(
      await screen.findByText('No releases of their own are in the catalog.'),
    ).toBeInTheDocument();
    expect(screen.getByText('Nobody else is credited with them.')).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Appearances' })).not.toBeInTheDocument();
    expect(screen.getByText('1 saved track')).toBeInTheDocument();
    expect(screen.getByText('Earlier: 1 saved album.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Spotify: The Glass Orchard' })).toBeInTheDocument();
    const completeness = screen.getByRole('region', { name: 'Completeness' });
    expect(completeness).toHaveTextContent('12 of 12 releases listed');
    expect(completeness).toHaveTextContent('1 release stored');
    const provenance = screen.getByRole('region', { name: 'Where the data comes from' });
    expect(provenance).toHaveTextContent('Joined by your decision, confirmed by you');
    expect(provenance).toHaveTextContent('Suggested, not joined. Matched by guess work, 60% sure');
    expect(provenance).toHaveTextContent('Not fetched by itself');
    expect(provenance).toHaveTextContent('discogs:5');
  });

  it('shows credits that name nobody and releases without a year', async () => {
    const dependencies = mockDependencies();
    const nobody = { id: null, name: 'Various', sources: ['bandcamp'], discogs_fetched_at: null };
    server.use(
      http.get(`${API}/releases`, () =>
        HttpResponse.json({
          items: [
            {
              id: 1,
              title: 'Loose Tapes',
              type: 'unknown',
              year: null,
              added_at: '2026-05-01T10:00:00Z',
              marks: { favourite: false, hidden: false, noted: false, tags: [] },
              editions: 1,
              saved: false,
              sources: ['bandcamp'],
              discogs_fetched_at: null,
              artists: [nobody, { ...nobody, name: 'Others' }],
            },
          ],
          next_cursor: null,
        }),
      ),
      http.get(`${API}/artists/1/collaborators`, () =>
        HttpResponse.json({
          items: [{ entry: nobody, shared_releases: 1, shared_tracks: 0 }],
          next_cursor: null,
        }),
      ),
    );
    renderApp('/artists/1?type=album', dependencies);
    const releases = await screen.findByRole('region', { name: 'Releases of their own' });
    expect(releases).toHaveTextContent('Various, Others');
    // The titles lead to their releases; the credits that name nobody lead nowhere.
    expect(
      within(releases).queryByRole('link', { name: /Various|Others/ }),
    ).not.toBeInTheDocument();
    const collaborators = await screen.findByRole('region', {
      name: 'Collaborators by shared work',
    });
    expect(within(collaborators).queryByRole('link')).not.toBeInTheDocument();
  });
});

describe('the search keys', () => {
  it('lead to the search page, and "/" is only a character inside a field', async () => {
    const user = userEvent.setup();
    renderApp('/');
    const name = await screen.findByRole('textbox', { name: 'Artist name or link' });
    await user.type(name, 'a/b');
    expect(name).toHaveValue('a/b');
    await user.click(document.body);
    await user.keyboard('k');
    await user.keyboard('/');
    const field = await screen.findByRole('searchbox', { name: 'Search the catalog' });
    await user.type(field, 'choir{Enter}');
    expect(await screen.findByRole('region', { name: 'Artists' })).toBeInTheDocument();
    await user.click(screen.getByRole('link', { name: /^Artists/ }));
    await screen.findByRole('region', { name: 'Artists' });
    await user.click(document.body);
    await user.keyboard('{Meta>}k{/Meta}');
    expect(await screen.findByText('Type a name or a title.')).toBeInTheDocument();
  });

  it('shows the words of the address when it changes under the field', async () => {
    const user = userEvent.setup();
    renderApp('/search?q=choir');
    const field = await screen.findByRole('searchbox', { name: 'Search the catalog' });
    expect(field).toHaveValue('choir');
    await user.click(
      within(screen.getByRole('navigation', { name: 'Main' })).getByRole('link', {
        name: 'Search',
      }),
    );
    await waitFor(() => {
      expect(field).toHaveValue('');
    });
  });
});
