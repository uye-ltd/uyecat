import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { describe, expect, it } from 'vitest';

import { createFollowed, createLibraryTracks, createPlaylists } from '@/shared/mocks/library-data';
import {
  createAllReleases,
  createReleaseDetail,
  createTrackDetail,
  createTracks,
} from '@/shared/mocks/records-data';
import { mockDependencies, renderApp, server, TEST_API } from '@tests/support';

const API = `${TEST_API}/api/v1`;

const list = (items: readonly unknown[]) => HttpResponse.json({ items, next_cursor: null });

describe('a release the sources say little about', () => {
  it('shows what there is and no more', async () => {
    const release = createAllReleases()[0]!;
    const full = createReleaseDetail(release);
    const [edition] = full.editions;
    const [spotify, discogs] = edition!.records;
    const dependencies = mockDependencies();
    server.use(
      http.get(`${API}/releases/101`, () =>
        HttpResponse.json({
          release: {
            ...release,
            year: null,
            saved: false,
            editions: 140,
            artists: [{ id: null, name: 'Various', sources: [], discogs_fetched_at: null }],
          },
          appearances: [],
          editions: [
            {
              ...edition,
              year: null,
              released: null,
              country: null,
              barcode: null,
              formats: [],
              tags: [],
              cover_url: null,
              buy_url: 'https://example.com/buy',
              labels: [],
              records: [
                {
                  ...spotify,
                  url: null,
                  fetched_at: null,
                  tracks: [
                    {
                      ...spotify!.tracks[0],
                      track_id: null,
                      artists: [{ id: null, name: 'Various' }],
                    },
                    { ...spotify!.tracks[1], artists: [{ id: null, name: 'A Guest' }] },
                  ],
                },
                { ...discogs, tracks: [], credits: [{ name: 'N', role: 'Producer', tracks: '' }] },
              ],
            },
          ],
          links: [{ ...full.links[1], status: 'confirmed', name: '', url: null, fetched_at: null }],
        }),
      ),
    );
    renderApp('/releases/101', dependencies);

    const editions = await screen.findByRole('region', { name: 'Editions' });
    expect(editions).toHaveTextContent('The first 1 by year.');
    expect(editions).toHaveTextContent('Not fetched by itself');
    expect(editions).toHaveTextContent('A Guest');
    expect(editions).toHaveTextContent('Producer N');
    expect(screen.getByText(/year unknown · 140 editions/)).toBeInTheDocument();
    expect(within(editions).getByRole('link', { name: 'At the source' })).toBeInTheDocument();
    // A record with no tracks, of a release with no artist to go to, offers no job.
    expect(within(editions).queryByRole('link', { name: /Load/ })).toBeNull();
    const links = screen.getByRole('region', { name: 'Why these records are one release' });
    expect(links).toHaveTextContent('confirmed by you');
    expect(links).toHaveTextContent('known from releases');
  });

  it('leads to the artist where no job can load the release itself', async () => {
    const release = createAllReleases()[0]!;
    const full = createReleaseDetail(release);
    const [edition] = full.editions;
    const dependencies = mockDependencies();
    server.use(
      http.get(`${API}/releases/101`, () =>
        HttpResponse.json({
          ...full,
          editions: [{ ...edition, records: [{ ...edition!.records[0], tracks: [] }] }],
        }),
      ),
    );
    renderApp('/releases/101', dependencies);
    expect(
      await screen.findByRole('link', { name: 'Load it from the page of Glass Orchard' }),
    ).toHaveAttribute('href', '/artists/1');
  });

  it('takes back to a confirmation what was confirmed before', async () => {
    const user = userEvent.setup();
    const release = createAllReleases()[0]!;
    const full = createReleaseDetail(release);
    const sent: string[] = [];
    const dependencies = mockDependencies();
    server.use(
      http.get(`${API}/releases/101`, () =>
        HttpResponse.json({ ...full, links: [{ ...full.links[3], status: 'confirmed' }] }),
      ),
    );
    server.events.on('request:start', ({ request }) => {
      if (request.method !== 'GET') {
        void request
          .clone()
          .text()
          .then((body) => sent.push(`${request.method} ${body}`));
      }
    });
    renderApp('/releases/101', dependencies);
    const unlink = await screen.findByRole('button', { name: 'Unlink discogs:501' });
    await waitFor(() => {
      expect(unlink).toBeEnabled();
    });
    await user.click(unlink);
    await user.click(
      within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Unlink' }),
    );
    await user.click(await screen.findByRole('button', { name: 'Undo unlinking discogs:501' }));
    await waitFor(() => {
      expect(sent).toHaveLength(2);
    });
    expect(sent[1]).toContain('"decision":"confirm"');
  });
});

describe('a track the sources say little about', () => {
  it('shows what there is and no more', async () => {
    const found = {
      ...createTracks()[0]!,
      duration_ms: null,
      isrc: null,
      year: null,
      explicit: true,
      release_title: null,
    };
    const detail = createTrackDetail(found);
    const dependencies = mockDependencies();
    server.use(
      http.get(`${API}/tracks`, () => list([found])),
      http.get(`${API}/tracks/1`, () =>
        HttpResponse.json({
          ...detail,
          artist_entries: [],
          tags: [],
          labels: [],
          appearances: [{ ...detail.appearances[0], released: null, url: null, cover_url: null }],
        }),
      ),
    );
    const user = userEvent.setup();
    renderApp('/tracks', dependencies);
    await user.click(await screen.findByRole('link', { name: 'Tidewater' }));
    expect(await screen.findByText(/no ISRC · explicit/)).toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'No cover of Low Tide' })).toBeInTheDocument();
  });
});

describe('a library with little to tell', () => {
  it('shows gaps as gaps', async () => {
    const [playlist] = createPlaylists();
    const [track] = createLibraryTracks(false);
    const [artist] = createFollowed(false);
    const dependencies = mockDependencies();
    server.use(
      http.get(`${API}/library/tracks`, () =>
        list([{ ...track, added_at: null, isrc: null, duration_ms: null, album: '' }]),
      ),
      http.get(`${API}/library/artists`, () =>
        list([{ ...artist, url: null, collected_at: null }]),
      ),
      http.get(`${API}/library/playlists`, () =>
        list([{ ...playlist, own: null, owner_name: null, url: null }]),
      ),
      http.get(`${API}/library/playlists/morning`, () =>
        HttpResponse.json({ ...playlist, own: null, owner_name: null, url: null }),
      ),
      http.get(`${API}/library/albums`, () => list([])),
    );
    const user = userEvent.setup();
    renderApp('/library', dependencies);
    expect(await screen.findByRole('link', { name: 'Load Glass Orchard' })).toBeInTheDocument();
    await user.click(screen.getByRole('tab', { name: 'Albums' }));
    expect(await screen.findByText(/No scan has found any/)).toBeInTheDocument();
    await user.click(screen.getByRole('tab', { name: 'Tracks' }));
    expect(await screen.findByRole('region', { name: 'Saved tracks' })).toHaveTextContent('–');
    await user.click(screen.getByRole('tab', { name: 'Playlists' }));
    await user.click(await screen.findByRole('link', { name: 'Morning Walk' }));
    expect(await screen.findByText('By unknown')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Open at Spotify' })).toHaveAttribute(
      'href',
      'https://open.spotify.com/playlist/morning',
    );
  });
});
